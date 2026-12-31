"""应用服务：把设备能力、功能注册表、SQLite 与串行任务队列装配起来。"""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import threading
import time
from collections import Counter
from datetime import datetime, timedelta

from .adventure.executor import execute_one
from .adventure.navigator import AdventureUI
from .adventure.planner import (choose_dispatch, fit_template_to_current_state, parse_time,
                                recommend_order, validate_plan_steps, validate_template_steps)
from .adventure.scanner import STATUS_LABEL, scan_all
from .context import Context
from .errors import StepError
from .framework.registry import ActionSpec, FeatureRegistry, FeatureSpec
from .framework.runtime import TaskCancelled, TaskRuntime, TaskWorker
from .framework.store import Store, now_iso
from .login_methods import (
    LoginMethodError, activate_login_method_config, describe_login_methods, require_login_method,
)
from .log_retention import clean_logs, normalized_policy, report_summary
from .mumu_discovery import resolve_mumu_paths
from .power_keepawake import SleepGuard
from .updater import UpdateManager
from .version import __version__

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class AppService:
    def __init__(self, db_path: str | None = None, *, start_worker: bool = True, logger=print):
        self.store = Store(db_path) if db_path else Store()
        self.logger = logger
        with open(os.path.join(ROOT, "config.json"), encoding="utf-8-sig") as f:
            self.config = json.load(f)
        # v3.4.0 旧便携包的用户配置仍是旧节奏。只有五项都保持出厂默认时才迁移，
        # 不覆盖用户自行调过的任何参数。
        co = self.config.setdefault("coinfarm", {})
        sweep = co.setdefault("sweep", {})
        old_cadence = (1.45, 4.3, 0.35, 0.018, 160)
        new_cadence = (3.6, 4.3, 1.1, 0.052, 105)
        if (co.get("start_delay_seconds"), co.get("ready_settle_seconds"),
                co.get("trigger_verify_seconds"), co.get("tap_gap_seconds"),
                sweep.get("duration_ms")) == old_cadence:
            co.update(start_delay_seconds=new_cadence[0], ready_settle_seconds=new_cadence[1],
                      trigger_verify_seconds=new_cadence[2], tap_gap_seconds=new_cadence[3])
            sweep["duration_ms"] = new_cadence[4]
        # 用户通过前端保存的本机节奏覆盖，位于 data/（更新时保留，不写回发行配置）。
        self._timing_override = os.path.join(ROOT, "data", "coinfarm_timing.json")
        try:
            with open(self._timing_override, encoding="utf-8") as f:
                saved_ms = float(json.load(f).get("tap_gap_ms"))
            if 12 <= saved_ms <= 120:
                co["tap_gap_seconds"] = saved_ms / 1000.0
        except (OSError, ValueError, TypeError):
            pass
        self.updater = UpdateManager(ROOT, self.config, logger=logger)
        self._server_port = None
        self.mumu_paths = resolve_mumu_paths(self.config)
        self.registry = FeatureRegistry()
        self._register_features()
        self.worker = TaskWorker(self.store, self._dispatch, logger=logger)
        self.logs_dir = os.path.join(ROOT, "logs")
        self._maintenance_stop = threading.Event()
        self._maintenance_thread = None
        self.log_retention_state = {
            "policy": normalized_policy(self.config), "last_report": None,
            "last_error": None, "runs": 0,
        }
        self._planner_stop = threading.Event()
        self._planner_wake = threading.Event()
        self._planner_thread = None
        self.sleep_guard = SleepGuard(log=logger)
        if start_worker:
            self.worker.start()
            self._start_log_maintenance()
            self._start_adventure_planner()
            self.updater.start_background_check()
        # 上次进程退出期间可能已在游戏里手工领取：启动时以已落盘的最新真实状态
        # 关闭过期的计划运行，避免显示有余次却被旧run预留扣成0。
        reconciled = self.store.reconcile_adventure_runs()
        if reconciled:
            logger(f"探险运行账本对账：{len(reconciled)}条已结束运行按最新实屏状态关闭（remaining attempts/同植物锁已释放）")

    def close(self):
        self.updater.stop()
        self._maintenance_stop.set()
        self._planner_stop.set()
        self._planner_wake.set()
        if self._maintenance_thread is not None:
            self._maintenance_thread.join(timeout=2.0)
        if self._planner_thread is not None:
            self._planner_thread.join(timeout=2.0)
        self.worker.stop()

    # ------------------------------------------------------- app update / feedback

    def update_status(self) -> dict:
        return self.updater.status()

    def check_update(self) -> dict:
        return self.updater.check()

    def install_update_and_restart(self) -> dict:
        """把已下载并校验的补丁应用到磁盘，然后让本机服务自行重启。"""
        if self.store.active_task() is not None:
            raise ValueError("当前有任务正在运行，请等待任务结束后再安装更新")
        status = self.updater.status()
        if not status.get("restart_required"):
            raise ValueError("当前没有已下载的更新")
        from tools.update_bootstrap import apply_pending_update
        applied = apply_pending_update(ROOT)
        self.updater._state.update(restart_required=False, downloaded_version=None,
                                   update_available=False, applied_version=applied)
        self.updater._save()
        port = int(self._server_port or 8765)
        helper = os.path.join(ROOT, "tools", "restart_console.py")
        if os.path.isfile(helper) and getattr(sys, "frozen", False) is False:
            flags = (getattr(subprocess, "DETACHED_PROCESS", 0) |
                     getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
            subprocess.Popen([sys.executable, helper, str(os.getpid()), str(port), sys.executable],
                             cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True)
            threading.Timer(1.1, lambda: os._exit(0)).start()
        return {"ok": True, "installed_version": applied, "restarting": os.path.isfile(helper),
                "message": f"已安装 v{applied}，正在重启本地控制台"}

    def export_diagnostics(self, **kwargs) -> dict:
        from .diagnostics_export import export_diagnostics
        return export_diagnostics(self, **kwargs)

    def coinfarm_timing(self) -> dict:
        """当前本机点击节奏及最近一次试跑判定（不把单轮结果当作长期保证）。"""
        co = self.config.get("coinfarm", {})
        result = {"tap_gap_ms": round(float(co.get("tap_gap_seconds", 0.052)) * 1000, 1),
                  "min_ms": 12, "max_ms": 120, "recommended_ms": [18, 52],
                  "target_plants_min": 13, "target_coins_min": 4000, "last_trial": None}
        for t in self.store.list_tasks(limit=100):
            payload = t.get("payload") or {}
            if t.get("feature") != "coinfarm" or not payload.get("timing_trial"):
                continue
            rec = {"task_id": t["id"], "status": t["status"], "tap_gap_ms": payload["timing_trial"].get("tap_gap_ms"),
                   "plants": None, "gain": None, "passed": False, "verdict": "试跑中…"}
            task_result = t.get("result") or {}
            rounds = task_result.get("rounds") or []
            if rounds:
                rd = rounds[0]; gesture = rd.get("gesture") or {}
                plants = gesture.get("verified_plants"); gain = rd.get("coins_gained")
                rec.update(plants=plants, gain=gain, sun_cost=gesture.get("sun_cost"),
                           sun_cost_source=gesture.get("sun_cost_source"))
                if not isinstance(plants, int):
                    rec["verdict"] = "株数未确认：请查看阳光扣费日志或稍后重试"
                elif plants >= result["target_plants_min"] and isinstance(gain, (int, float)) and gain >= result["target_coins_min"]:
                    rec["passed"] = True
                    rec["verdict"] = f"本次通过：种植{plants}/15，金币+{gain}（建议再跑几轮观察稳定）"
                else:
                    rec["verdict"] = f"本次未达标：种植{plants}/15，金币+{gain if gain is not None else '?'}；可适当调整节奏后再试"
            elif t.get("status") in ("failed", "cancelled", "stopped"):
                rec["verdict"] = "试跑未完成：" + str(t.get("error") or f"任务{t['status']}")[:160]
            result["last_trial"] = rec
            break
        return result

    def set_coinfarm_timing(self, tap_gap_ms) -> dict:
        if isinstance(tap_gap_ms, bool) or not isinstance(tap_gap_ms, (int, float)):
            raise ValueError("tap_gap_ms 必须是12到120之间的数字")
        tap_gap_ms = float(tap_gap_ms)
        if not (12 <= tap_gap_ms <= 120):
            raise ValueError("点击间隔必须在12ms到120ms之间")
        tap_gap_ms = round(tap_gap_ms, 1)
        self.config.setdefault("coinfarm", {})["tap_gap_seconds"] = tap_gap_ms / 1000.0
        os.makedirs(os.path.dirname(self._timing_override), exist_ok=True)
        tmp = self._timing_override + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"tap_gap_ms": tap_gap_ms, "saved_at": now_iso()}, f, ensure_ascii=False)
        os.replace(tmp, self._timing_override)
        return self.coinfarm_timing()

    # ------------------------------------------------------------ housekeeping

    def _start_log_maintenance(self):
        """随生产服务定期清理日志证据；测试/只读服务(start_worker=False)不启线程、不动日志。"""
        policy = self.log_retention_state["policy"]
        if not policy["enabled"]:
            return
        initial = float(policy["initial_delay_seconds"])
        interval = float(policy["interval_minutes"]) * 60.0

        def loop():
            if self._maintenance_stop.wait(initial):
                return
            while not self._maintenance_stop.is_set():
                try:
                    # 自动化任务进行中不做批量删除，避免与截图/日志写入争用；下次周期再试。
                    if self.store.active_task() is None:
                        report = clean_logs(self.logs_dir, policy)
                        self.log_retention_state["runs"] += 1
                        self.log_retention_state["last_report"] = report_summary(report)
                        self.log_retention_state["last_error"] = None
                        if report["deleted_count"] or report["errors"]:
                            self.logger(
                                f"🧹 日志自动清理：删除 {report['deleted_count']} 个文件，"
                                f"释放 {report['freed_bytes'] / 1048576:.1f}MB；"
                                f"保留 {report['after']['files']} 个 / {report['after']['bytes'] / 1048576:.1f}MB "
                                f"（上限 {policy['max_total_mb']:g}MB，保留 {policy['keep_days']:g} 天）。"
                            )
                except Exception as exc:
                    self.log_retention_state["last_error"] = str(exc)
                    self.logger(f"日志自动清理失败（不影响任务）：{exc}")
                if self._maintenance_stop.wait(interval):
                    break

        self._maintenance_thread = threading.Thread(target=loop, name="pvz-log-retention", daemon=True)
        self._maintenance_thread.start()

    # ---------------------------------------------------- adventure planner

    def _planner_config(self):
        c = self.config.get("adventure_planner", {})
        return {"enabled": bool(c.get("enabled", True)), "grace_seconds": float(c.get("grace_seconds", 30)),
                "retry_seconds": float(c.get("retry_seconds", 45)), "max_late_minutes": float(c.get("max_late_minutes", 20)),
                "poll_seconds": float(c.get("poll_seconds", 30)), "prevent_sleep": bool(c.get("prevent_sleep", True))}

    def _planner_kick(self, **extra):
        now = datetime.now().astimezone()
        extra.setdefault("next_wake_at", now.isoformat(timespec="seconds"))
        self.store.set_planner_state(**extra)
        self._planner_wake.set()

    def _start_adventure_planner(self):
        if not self._planner_config()["enabled"]:
            return
        def loop():
            try:
                if self._planner_stop.wait(0.8):
                    return
                while not self._planner_stop.is_set():
                    try:
                        self._adventure_planner_tick()
                    except Exception as exc:
                        self.store.set_planner_state(last_error=str(exc))
                        self.logger(f"探险规划调度异常（不影响现有任务）：{exc}")
                    # 最多30s醒一次：既处理墙钟/睡眠恢复，也及时响应UI修改。
                    self._planner_wake.wait(timeout=min(self._planner_config()["poll_seconds"], 30.0))
                    self._planner_wake.clear()
            finally:
                # SetThreadExecutionState是线程级状态：必须在持有它的调度线程自己释放。
                self.sleep_guard.release()
        self._planner_thread = threading.Thread(target=loop, name="pvz-adventure-planner", daemon=True)
        self._planner_thread.start()

    def _adventure_planner_tick(self):
        cfg = self._planner_config()
        if not cfg["enabled"]:
            return
        now = datetime.now().astimezone()
        plan = self.store.current_adventure_plan()
        if not plan or plan["status"] not in ("active", "paused", "needs_attention"):
            self.sleep_guard.release()
            state = self.store.get_planner_state()
            if state.get("phase") not in (None, "idle", "completed"):
                self.store.set_planner_state(phase="idle", pending_task_id=None)
            return
        plan_id = plan["id"]
        # 到期将exploring标due，便于接管前看见。
        for r in self.store.active_adventure_runs(plan_id):
            due = parse_time(r["due_at"])
            if due and due <= now and r["status"] == "exploring":
                self.store.update_adventure_run(r["id"], status="due")
        active_runs = self.store.active_adventure_runs(plan_id)
        due_runs = [r for r in active_runs if r["status"] in ("due", "claiming") or
                    (r["status"] == "exploring" and (parse_time(r["due_at"]) or now) <= now)]
        state = self.store.get_planner_state()
        pending_id = state.get("pending_task_id")
        if pending_id:
            pending = self.store.get_task(pending_id)
            if pending and pending["status"] in ("queued", "running", "cancel_requested"):
                if cfg["prevent_sleep"] and plan["status"] in ("active", "paused"):
                    self.sleep_guard.acquire()
                self.store.set_planner_state(phase="running", current_task_id=pending_id, last_error=None)
                return
            state = self.store.get_planner_state()
            state["pending_task_id"] = None
            self.store.set_planner_state(pending_task_id=None, current_task_id=None)
        next_at = parse_time(state.get("next_wake_at"))
        start_now = plan["status"] == "active" and next_at is not None and next_at <= now
        claim_due = bool(due_runs) and plan["status"] in ("active", "paused")
        if not start_now and not claim_due:
            # 有未来探险或等待派发队列时保持电脑可运行；暂停后无即将到期资源则释放。
            if cfg["prevent_sleep"] and plan["status"] in ("active", "paused") and (active_runs or plan["steps"]):
                self.sleep_guard.acquire()
            else:
                self.sleep_guard.release()
            if state.get("phase") not in ("waiting",):
                self.store.set_planner_state(phase="waiting", current_task_id=None)
            return
        active = self.store.active_task()
        if active:
            if active["feature"] == "adventure" and active["action"] == "plan_cycle":
                return
            # 已由用户请求停止的任务不能再标记为探险抢占，否则会意外续跑。
            if (active["feature"] == "coinfarm" and active["status"] == "running"
                    and plan["status"] == "active" and plan["settings"].get("preempt_coinfarm", True)):
                res = self.store.request_preemption(active["id"], "探险计划到期：请求在当前轮金币结算并回地图后暂停，稍后续跑剩余轮数")
                if res.get("ok"):
                    self.store.set_planner_state(phase="preempt_requested", preempted_task_id=active["id"],
                                                  next_wake_at=now.isoformat(timespec="seconds"))
                    self.logger("⏰ 探险计划到期：已请求金币工坊在本轮安全结算后暂停；接管续排后恢复剩余轮数")
            return
        task = self.store.create_task("adventure", "plan_cycle", {"plan_id": plan_id}, priority=100)
        self.store.set_planner_state(phase="running", pending_task_id=task["id"], current_task_id=task["id"],
                                      last_error=None, last_cycle_started_at=now.isoformat(timespec="seconds"))
        self.worker.wake()

    def adventure_plan_save(self, steps, *, name=None, settings=None):
        # 保存前再对账一次（运行中的领取可能刚由手动作业完成），随后校验用最新次数。
        self.store.reconcile_adventure_runs()
        existing = self.store.current_adventure_plan()
        merged = dict(existing.get("settings", {})) if existing else {
            "auto_shutdown": True, "preempt_coinfarm": True, "resume_interrupted": True, "allow_fallback": True,
        }
        for k in ("auto_shutdown", "preempt_coinfarm", "resume_interrupted", "allow_fallback"):
            if isinstance(settings, dict) and k in settings:
                merged[k] = bool(settings[k])
        if not merged.get("allow_fallback", True) and any(bool(s.get("is_fallback")) for s in steps):
            raise ValueError("存在“仅作补位”的步骤，但已关闭补位池；请移除补位步骤或重新允许补位")
        clean, err = validate_plan_steps(steps, self.store.catalog, self.store.adventure_state_map(),
                                         self.store.active_adventure_runs())
        if err:
            raise ValueError(err)
        plan = self.store.save_adventure_plan(clean, name=name, settings=merged)
        self._planner_kick(phase="queued" if plan["status"] == "active" else "idle")
        return plan

    def adventure_plan_action(self, action: str, plan_id: str | None = None):
        plan = self.store.current_adventure_plan()
        if not plan or (plan_id and plan["id"] != plan_id):
            raise ValueError("当前没有匹配的探险计划")
        if action == "start":
            if plan["status"] == "active":
                self._planner_kick()
                return plan
            if not plan["steps"] and not self.store.active_adventure_runs(plan["id"]):
                raise ValueError("计划里还没有步骤")
            plan = self.store.set_adventure_plan_status("active", plan_id=plan["id"])
            self._planner_kick(phase="queued", last_error=None)
        elif action == "pause":
            plan = self.store.set_adventure_plan_status("paused", plan_id=plan["id"])
            self._planner_wake.set()
        elif action == "resume":
            plan = self.store.set_adventure_plan_status("active", plan_id=plan["id"])
            self._planner_kick(phase="queued", last_error=None)
        elif action == "cancel":
            plan = self.store.set_adventure_plan_status("cancelled", plan_id=plan["id"])
            self._planner_wake.set()
        else:
            raise ValueError("未知计划操作")
        return plan

    def adventure_plan_payload(self):
        plan = self.store.current_adventure_plan()
        if plan is None:
            old = self.store.current_adventure_plan(include_finished=True)
            plan = old
        state = self.store.get_planner_state()
        return {"plan": plan, "active_runs": self.store.active_adventure_runs(),
                "recent_runs": self.store.list_adventure_runs(limit=24), "scheduler": state,
                "sleep_guard_active": self.sleep_guard.active,
                "templates": self.store.list_adventure_plan_templates()}

    # ------------------------------------------- reusable daily plan templates

    def adventure_template_save(self, *, template_id=None, name=None, steps=None, settings=None):
        name = str(name or "").strip()
        if not name:
            raise ValueError("请填写模板名称")
        if len(name) > 40:
            raise ValueError("模板名称最多40个字符")
        clean, err = validate_template_steps(steps if isinstance(steps, list) else [], self.store.catalog)
        if err:
            raise ValueError(err)
        existing = self.store.get_adventure_plan_template(template_id) if template_id else None
        if template_id and existing is None:
            raise ValueError("模板不存在或已删除，无法更新")
        merged = dict(existing.get("settings", {})) if existing else {}
        merged.setdefault("auto_shutdown", True)
        merged.setdefault("preempt_coinfarm", True)
        merged.setdefault("resume_interrupted", True)
        merged.setdefault("allow_fallback", True)
        if isinstance(settings, dict):
            for k in ("auto_shutdown", "preempt_coinfarm", "resume_interrupted", "allow_fallback"):
                if k in settings:
                    merged[k] = bool(settings[k])
        return self.store.save_adventure_plan_template(name=name, steps=clean, settings=merged, template_id=template_id)

    def adventure_template_delete(self, template_id: str):
        if not self.store.delete_adventure_plan_template(template_id):
            raise ValueError("模板不存在或已删除")
        return {"deleted": template_id}

    def adventure_template_apply(self, template_id: str, *, start: bool = False):
        tpl = self.store.get_adventure_plan_template(template_id)
        if not tpl:
            raise ValueError("模板不存在或已删除")
        current = self.store.current_adventure_plan()
        active_runs = self.store.active_adventure_runs()
        if (current and current["status"] in ("active", "paused", "needs_attention")) or active_runs:
            raise ValueError("今日计划仍在执行/待处理（或还有未结束探险），不能套用模板覆盖。请先完成当前计划，或在今日计划中取消后再套用。")
        self.store.reconcile_adventure_runs()
        fitted, adjustments = fit_template_to_current_state(tpl["steps"], self.store.catalog,
                                                            self.store.adventure_state_map(), [])
        if not fitted:
            detail = "；".join(f"{x['name']} 需要{x['requested']}次/今日可用{x['applied']}次（{x['reason']}）" for x in adjustments[:4])
            raise ValueError("按今日实际状态，这份模板没有可安排的步骤，未修改今日计划。" + (detail or "请先同步探险状态"))
        now = datetime.now().astimezone()
        settings = dict(tpl.get("settings") or {})
        settings.update({"template_id": tpl["id"], "template_name": tpl["name"], "template_applied_at": now.isoformat(timespec="seconds")})
        plan_name = f"{now.strftime('%m月%d日')} · {tpl['name']}"
        plan = self.store.save_adventure_plan(fitted, name=plan_name[:64], settings=settings)
        if start:
            plan = self.adventure_plan_action("start", plan["id"])
        else:
            self.store.set_planner_state(phase="idle")
            self._planner_wake.set()
        return {"ok": True, "template_id": tpl["id"], "template_name": tpl["name"],
                "started": plan["status"] == "active", "plan": plan,
                "adjustments": adjustments,
                "summary": f"已套用模板「{tpl['name']}」：{len(fitted)}个步骤" + (f"；今日余量不足已裁剪{len(adjustments)}种植物" if adjustments else "")}

    def _planner_adopt_local_estimates(self, plan, rt):
        """首次接管：把本系统以前executor_after_start留下started_estimate的进行中项转成可调度run。"""
        active = self.store.active_adventure_runs(plan["id"])
        linked = {r["item_id"] for r in active}
        states = self.store.adventure_state_map()
        by = {x["id"]: x for x in self.store.catalog["items"]}
        now = datetime.now().astimezone()
        for iid, st in states.items():
            if st["status"] != "exploring" or iid in linked:
                continue
            est = (st.get("details") or {}).get("started_estimate") or {}
            at = parse_time(est.get("at"))
            item = by.get(iid, {})
            if at is None or not item.get("duration_seconds"):
                continue
            run = self.store.create_adventure_run(plan_id=plan["id"], step_id=None, item_id=iid,
                                                  started_at=at.isoformat(timespec="seconds"), duration_seconds=item["duration_seconds"],
                                                  task_id=None, source="adopted_local_estimate",
                                                  details={"reason": "接管以前系统记录的进行中探险", "adopted_at": now.isoformat(timespec="seconds")})
            if at + timedelta(seconds=item["duration_seconds"]) <= now:
                self.store.update_adventure_run(run["id"], status="due")
            rt.log(f"  [规划接管] {iid} {item.get('name')}：采用历史开始时间{at.isoformat(timespec='seconds')}，预计{run['due_at']}到期")

    def _run_adventure_plan_cycle(self, task: dict, rt: TaskRuntime) -> dict:
        """到期自动周期：OpenGame→领取→更新runs→动态派发→安全关机/下次唤醒。"""
        from .device_power import shutdown_mumu, stop_game
        from .modules.open_game import OpenGame
        plan = self.store.current_adventure_plan()
        pid = (task.get("payload") or {}).get("plan_id")
        if not plan or (pid and plan["id"] != pid) or plan["status"] not in ("active", "paused", "needs_attention"):
            self.store.set_planner_state(phase="idle", pending_task_id=None, current_task_id=None)
            return {"skipped": True, "reason": "no_active_plan"}
        plan_id = plan["id"]
        settings = plan.get("settings", {})
        cfg = self._planner_config()
        result = {"plan_id": plan_id, "claimed": [], "started": [], "runs": [], "evaluated_at": now_iso()}
        ctx = None
        cycle_error = None
        try:
            rt.progress(3, "探险周期：启动/接管MuMu与游戏")
            ctx = self._make_ctx(rt)
            ctx.ensure_device()
            if not OpenGame(ctx).run():
                raise StepError("到期周期未能到稳定主界面")
            rt.progress(20, "探险周期：接管已有记录并领取到期奖励")
            self._planner_adopt_local_estimates(plan, rt)
            due_runs = [r for r in self.store.active_adventure_runs(plan_id)
                        if (parse_time(r["due_at"]) or datetime.now().astimezone()) <= datetime.now().astimezone()]
            for r in due_runs:
                if r["status"] in ("exploring", "starting"):
                    self.store.update_adventure_run(r["id"], status="due")
            if plan["status"] in ("active", "paused") and due_runs:
                claim_result = self._run_adventure_claim(dict(task, payload={}), rt)
                result["claim_result"] = {k: claim_result.get(k) for k in ("claimed_ids", "reconciled_ids", "skipped_ids", "ad_watched")}
                # _run_adventure_claim在成功后会立即把已终态的计划run对账关闭，
                # 因此不能用下面“仍active的run”统计本次实际领取；以它返回的事实清单为准。
                result["claimed"] = list(claim_result.get("claimed_ids") or [])
                result["reconciled"] = list(claim_result.get("reconciled_ids") or [])
                states = self.store.adventure_state_map()
                for r in self.store.active_adventure_runs(plan_id):
                    if r["status"] in ("due", "claiming") and states.get(r["item_id"], {}).get("status") in ("available", "exhausted"):
                        details = dict(r.get("details") or {})
                        details["claim"] = "confirmed_received_terminal_state_after_claim_cycle"
                        details["terminal_screen_status"] = states[r["item_id"]]["status"]
                        self.store.update_adventure_run(r["id"], status="claimed", claimed_at=now_iso(), finished_at=now_iso(), details=details)
                        if r["item_id"] not in result["claimed"]:
                            result["claimed"].append(r["item_id"])
            rt.progress(50, "探险周期：核对空闲小队并动态续排")
            still_due = [r for r in self.store.active_adventure_runs(plan_id) if r["status"] in ("due", "claiming") or
                         (r["status"] == "exploring" and (parse_time(r["due_at"]) or datetime.now().astimezone()) <= datetime.now().astimezone())]
            if plan["status"] == "active" and not still_due:
                states = self.store.adventure_state_map()
                active_runs = self.store.active_adventure_runs(plan_id)
                blocked = {r["item_id"] for r in active_runs}
                blocked |= {iid for iid, st in states.items() if st["status"] in ("exploring", "completed")}
                idle = int(self.store.get_meta("idle_squads", "0"))
                usable = {iid: (max(0, int(st["remaining_attempts"])) if st.get("remaining_attempts") is not None and st["status"] == "available" else 0)
                          for iid, st in states.items()}
                planned = self.store.list_adventure_plan_steps(plan_id, "planned")
                chosen = choose_dispatch(planned, blocked, idle, usable, allow_fallback=settings.get("allow_fallback", True))
                if chosen:
                    ids = [s["item_id"] for s in chosen]
                    rt.log("🧭 动态派发：" + "、".join(f"{s['name'] or s['item_id']}({s['duration']})" for s in chosen)
                           + f"；当前空闲小队{idle}，同植物互斥" + ("，使用补位池" if any(s["is_fallback"] for s in chosen) else ""))
                    explored = None
                    try:
                        explored = self._run_adventure_explore(dict(task, payload={"item_ids": ids}), rt)
                        started_ids = explored.get("started", [])
                    except Exception as exc:
                        # 部分已开始的情况：只认屏/DB已写exploring的，不把失败者记active。
                        started_ids = [iid for iid in ids if self.store.adventure_state_map()[iid]["status"] == "exploring"]
                        for iid in started_ids:
                            rt.log(f"  [规划对账] {iid} 在异常前已确认exploring，仍记入运行账本", level="warning")
                        cycle_error = f"续排部分失败：{exc}"
                    states_after = self.store.adventure_state_map()
                    for step in chosen:
                        iid = step["item_id"]
                        if iid not in started_ids:
                            continue
                        est = (states_after[iid].get("details") or {}).get("started_estimate") or {}
                        started_at = est.get("at") or now_iso()
                        run = self.store.create_adventure_run(plan_id=plan_id, step_id=step["id"], item_id=iid,
                                                               started_at=started_at, duration_seconds=int(step["duration_seconds"]),
                                                               task_id=task["id"])
                        result["started"].append({"run_id": run["id"], "item_id": iid, "name": step.get("name"),
                                                  "due_at": run["due_at"], "duration": step.get("duration"),
                                                  "fallback": step.get("is_fallback")})
                        result["runs"].append(run)
                    if cycle_error:
                        raise StepError(cycle_error)
            # 计算下一唤醒；有未出发但外部占用未知时给出需处理，不无限开关机。
            plan_after = self.store.current_adventure_plan()
            active_after = self.store.active_adventure_runs(plan_id)
            planned_after = self.store.list_adventure_plan_steps(plan_id, "planned")
            now = datetime.now().astimezone()
            if plan_after and plan_after["status"] == "active" and not active_after and not planned_after:
                self.store.set_adventure_plan_status("completed", plan_id=plan_id)
                self.store.set_planner_state(phase="completed", next_wake_at=None, pending_task_id=None,
                                              current_task_id=None, last_success_at=now.isoformat(timespec="seconds"),
                                              last_result={"claimed": len(result["claimed"]), "reconciled": len(result.get("reconciled", [])),
                                                           "started": len(result["started"])})
                result["plan_completed"] = True
                rt.log("✅ 探险计划全部步骤已完成并领取完毕", level="success")
            elif still_due:
                oldest = min(still_due, key=lambda r: r["due_at"])
                overdue = (now - parse_time(oldest["due_at"])).total_seconds()
                if overdue > cfg["max_late_minutes"] * 60:
                    msg = f"到期后等待超过{cfg['max_late_minutes']:g}分钟仍未完成：{oldest['item_id']} {oldest['due_at']}"
                    self.store.set_adventure_plan_status("needs_attention", plan_id=plan_id, error=msg)
                    self.store.set_planner_state(phase="needs_attention", next_wake_at=None, pending_task_id=None, current_task_id=None, last_error=msg)
                    rt.log("⚠ " + msg + "；停止自动重试，请在游戏确认后恢复计划。", level="warning")
                else:
                    nxt = now + timedelta(seconds=cfg["retry_seconds"])
                    self.store.set_planner_state(phase="waiting_retry", next_wake_at=nxt.isoformat(timespec="seconds"),
                                                  pending_task_id=None, current_task_id=None)
                    result["next_wake_at"] = nxt.isoformat(timespec="seconds"); result["retry_due"] = True
                    rt.log(f"⏳ 到期项尚未显示已完成（可能计时刚到/界面慢）：不盲领，{cfg['retry_seconds']:g}秒后重查", level="warning")
            elif active_after:
                nxt = min(parse_time(r["due_at"]) for r in active_after)
                self.store.set_planner_state(phase="waiting", next_wake_at=nxt.isoformat(timespec="seconds"),
                                              pending_task_id=None, current_task_id=None, last_success_at=now.isoformat(timespec="seconds"),
                                              last_result={"claimed": len(result["claimed"]), "reconciled": len(result.get("reconciled", [])),
                                                           "started": len(result["started"])})
                result["next_wake_at"] = nxt.isoformat(timespec="seconds")
                rt.log(f"⏰ 下一唤醒：{nxt.isoformat(timespec='seconds')}（有{len(active_after)}条进行中）")
            elif plan_after and plan_after["status"] == "paused":
                self.store.set_planner_state(phase="paused", next_wake_at=None, pending_task_id=None, current_task_id=None)
                result["paused"] = True
                rt.log("⏸ 探险计划已暂停：不再派新任务；已出发的探险仍保留在游戏里。")
            elif planned_after:
                msg = "计划仍有待命步骤，但当前没有可调度的空闲小队（可能是外部/手工开始且没有本地计时）"
                self.store.set_adventure_plan_status("needs_attention", plan_id=plan_id, error=msg)
                self.store.set_planner_state(phase="needs_attention", next_wake_at=None, pending_task_id=None, current_task_id=None, last_error=msg)
                rt.log("⚠ " + msg + "；请先领取或在界面恢复/重排计划。", level="warning")
            else:
                self.store.set_planner_state(phase="paused", next_wake_at=None, pending_task_id=None, current_task_id=None)
            # 自动关机：只在正常完成本周期的设备操作后执行；若有设备错误把现场留给你。
            if settings.get("auto_shutdown", True):
                stop = stop_game(ctx)
                power = shutdown_mumu(self.config, log=rt.log)
                result["power"] = {"game_stop": stop, "mumu_shutdown": power}
                if power.get("ok"):
                    rt.log("⏻ 本周期的领取/续排已落库，MuMu已请求关闭；等待下一到期时间自动开机。", level="success")
                else:
                    rt.log("⚠ 自动关闭MuMu未确认，计划仍会按到期时间尝试；请检查模拟器。", level="warning")
            return result
        except Exception as exc:
            cycle_error = str(exc)
            self.store.set_adventure_plan_status("needs_attention", plan_id=plan_id, error=cycle_error)
            self.store.set_planner_state(phase="needs_attention", next_wake_at=None, pending_task_id=None,
                                          current_task_id=None, last_error=cycle_error)
            rt.log(f"⚠ 自动探险周期未完成：{exc}；不盲目继续开关机，计划需处理。已出发的探险仍保留，稍后可恢复对账。", level="warning")
            raise
        finally:
            try:
                self._planner_maybe_resume_coinfarm(rt)
            except Exception as exc:
                rt.log(f"警告：恢复被抢占的金币任务失败：{exc}", level="warning")

    def _planner_maybe_resume_coinfarm(self, rt):
        state = self.store.get_planner_state()
        tid = state.get("preempted_task_id")
        if not tid:
            return
        t = self.store.get_task(tid)
        if not t or t["status"] in ("queued", "running", "cancel_requested"):
            return
        plan = self.store.current_adventure_plan()
        settings = (plan or {}).get("settings", {})
        preempted = bool(t.get("preempt_requested"))
        if not preempted or not settings.get("resume_interrupted", True) or settings.get("preempt_coinfarm", True) is False:
            self.store.set_planner_state(preempted_task_id=None)
            return
        # 金币任务安全收尾后 TaskWorker 写入 stopped；兼容旧的 cancelled 状态。
        if t["status"] in ("stopped", "cancelled") and t.get("result"):
            payload = t.get("payload") or {}
            requested = int(payload.get("rounds", 0) or 0)
            completed = int(t["result"].get("completed_rounds") or 0)
            remaining = max(0, requested - completed) if requested > 0 else 0
            if requested > 0 and remaining <= 0:
                self.store.set_planner_state(preempted_task_id=None)
                return
            nt_payload = {"rounds": remaining, "resume_of": tid}
            # 关机选择属于整项金币工作：被探险抢占只是分段，最后一段完成仍按选项收尾。
            if payload.get("shutdown_after") is True:
                nt_payload["shutdown_after"] = True
            if payload.get("manual_lineup") is True:
                nt_payload["manual_lineup"] = True
                lineup = t["result"].get("lineup") or {}
                nt_payload["manual_confirmed"] = lineup.get("manual") is True and lineup.get("confirmed") is True
            nt = self.store.create_task("coinfarm", "run", nt_payload, priority=45)
            self.store.set_planner_state(preempted_task_id=None, resumed_task_id=nt["id"])
            self.worker.wake()
            rt.log(f"▶ 已创建金币工坊续跑段 `{nt['id']}`：原任务 `{tid}` 已完成{completed}轮，本次继续{remaining if remaining else 0}轮"
                   f"{'（连续模式）' if remaining == 0 else ''}", level="success")
        else:
            self.store.set_planner_state(preempted_task_id=None)

    # ------------------------------------------------------------ registration

    def _register_features(self):
        r = self.registry
        r.register(
            FeatureSpec(
                id="coinfarm", name="金币工坊", tagline="任意世界自动定位 · 空卡组自动重选 · 变身原始向日葵金币流",
                description="定位功夫世界第18天，首轮自动配卡或人工选卡。连续种植三列共15株，按开战前后的阳光扣费核对株数。划屏收集至金币读数稳定，暂停重开，结束后返回功夫世界地图。",
                status="ready", icon="coins", accent="#ffd05a", order=5,
                actions=(ActionSpec("run", "开始刷金币", "可指定轮数或连续循环。人工选卡时请在模拟器选好卡并点击右下角「开始战斗」，后续自动复用。"),),
            ),
            {"run": self._run_coinfarm},
        )
        r.register(
            FeatureSpec(
                id="adventure", name="植物探险", tagline="选植物 → 自动选择 → 开始探险",
                description="盘点了 9 个页签、18 个世界、40 个探险位置。扫描只读画面；执行只点行内【开始】、弹窗【自动选择】和变紫后的【开始探险】，从不点次数“+”、立即完成或中止。",
                status="ready", icon="compass", accent="#f6b94a", order=10,
                actions=(
                    ActionSpec("scan", "扫描全部探险状态", "逐页滚动并重新识别 40 项状态，只读不点开始。"),
                    ActionSpec("explore", "按选择开始探险", "用户选择可开始且有空闲小队的植物后串行执行。"),
                    ActionSpec("claim", "快速领取已完成奖励", "按本系统启动时间+冒险时长预测到期项，只访问命中位置；点完成横幅后直接点紫色完成探险，不观看广告；来源未知才回退全量扫描。"),
                    ActionSpec("plan_cycle", "执行探险计划自动周期", "系统调度使用：到期启动MuMu、领奖、按动态队列续排、关闭设备。"),
                ),
            ),
            {"scan": self._run_adventure_scan, "explore": self._run_adventure_explore, "claim": self._run_adventure_claim,
             "plan_cycle": self._run_adventure_plan_cycle},
        )
        r.register(
            FeatureSpec(
                id="game", name="设备与游戏", tagline="启动 / 接管游戏到稳定主界面",
                description="启动前先选择登录方式；只点击选中的登录按钮，再由启动守卫处理公告等每日弹窗与加载。默认官方登录。",
                status="ready", icon="gamepad", accent="#5bd5c5", order=20,
                actions=(ActionSpec("open_game", "打开游戏到主界面"),),
            ),
            {"open_game": self._run_open_game},
        )
        r.register(
            FeatureSpec(
                id="signin", name="每日签到", tagline="自适应月历 · 只领一次 · 全流程留证",
                description="主页实时定位签到入口；位置无关识别今日高亮框与框内绿勾，奖励内容/天数变化不影响；自动兼容入口即签、点今日格领取、奖励层关闭；未知需要点领取/购买的页面保守停手留证；同日成功后不再重复点。",
                status="ready", icon="calendar", accent="#fb8c6b", order=30,
                actions=(ActionSpec("run", "执行每日签到", "只领一次：定位签到入口→读取月历→必要时点今日高亮框/安全关闭奖励层→复核绿勾或红点消失。今天首次接入先不擅自实机消费，待明天验证。"),),
            ),
            {"run": self._run_signin},
        )
        r.register(
            FeatureSpec(
                id="friend_like", name="好友点赞", tagline="日常 → 好友 → 一键点赞 · 复核回主页",
                description="实时确认稳定主页，按模板打开日常好友面板；按按钮金色/灰色判断可点或已点，点击后复核变灰才记成功；只点验证过的关闭X并确认回到稳定主页。",
                status="ready", icon="heart", accent="#b9a2ff", order=40,
                actions=(ActionSpec("run", "执行好友一键点赞", "主页→日常→好友→一键点赞，复核按钮变灰后关闭好友面板并确认稳定主页；已点灰按钮不重复点。"),),
            ),
            {"run": self._run_friend_like},
        )
        r.register(
            FeatureSpec(
                id="courtyard", name="创意庭院签到", tagline="竞技 → 创意庭院 · 核对游玩币 / 创作币",
                description="主世界打开竞技，在竞技弹窗矩形内实时定位位置可变的【创意庭院】入口；进入创作关卡后只读取底部游玩币与创作币数量，不点创作、购买或领奖；随后识别右上角×返回并确认稳定主页。",
                status="ready", icon="sprout", accent="#4f9c62", order=45,
                actions=(ActionSpec("run", "执行创意庭院签到", "主页→竞技→矩形框内实时定位创意庭院→读取游玩币与创作币→右上角×返回主页。只读核对，不做其它操作。"),),
            ),
            {"run": self._run_courtyard},
        )

    # ------------------------------------------------------------ task API

    def submit(self, feature: str, action: str, payload: dict | None = None) -> dict:
        spec = self.registry.get(feature)
        if spec is None:
            raise ValueError(f"未知功能：{feature}")
        if action not in {a.id for a in spec.actions}:
            raise ValueError(f"功能 {feature} 未声明动作：{action}")
        if self.registry.handler(feature, action) is None:
            raise ValueError(f"功能 {feature}.{action} 还在建设中，不能执行")
        task = self.store.create_task(feature, action, payload or {})
        self.worker.wake()
        return task

    # ------------------------------------------------------------ 登录方式

    def login_options(self) -> dict:
        """当前可选登录方式与配置状态（供 overview / 接口 / 诊断共用）。"""
        return describe_login_methods(self.config)

    def require_login_mode(self, mode=None) -> str:
        """校验调用方传入的登录方式，返回规范化 id；不可用时抛 LoginMethodError。"""
        return require_login_method(self.config, mode).id

    def set_login_mode(self, mode: str) -> dict:
        """设置本次服务运行期间的默认登录方式（不写回 config.json）。"""
        method = require_login_method(self.config, mode)
        activate_login_method_config(self.config, method)
        return self.login_options()

    def validate_explore_ids(self, item_ids) -> tuple[list[str], str | None]:
        if not isinstance(item_ids, list) or not item_ids or not all(isinstance(x, str) for x in item_ids):
            return [], "item_ids 必须是非空字符串数组"
        if len(set(item_ids)) != len(item_ids):
            return [], "item_ids 有重复项"
        if len(item_ids) > 10:
            return [], "一次最多选择 10 项"
        items = {x["id"]: x for x in self.store.catalog["items"]}
        unknown = [x for x in item_ids if x not in items]
        if unknown:
            return [], f"名录中不存在：{', '.join(unknown)}"
        states = self.store.adventure_state_map()
        for iid in item_ids:
            st = states[iid]["status"]
            if st != "available":
                return [], f"{iid} 当前状态为 {STATUS_LABEL.get(st, st)}，只能选择『可开始』"
            if states[iid]["remaining_attempts"] == 0:
                return [], f"{iid} 剩余次数为 0"
        idle = int(self.store.get_meta("idle_squads", "0"))
        if len(item_ids) > idle:
            return [], f"空闲小队只有 {idle} 个，却选择了 {len(item_ids)} 项"
        return item_ids, None

    def _dispatch(self, task: dict, rt: TaskRuntime) -> dict:
        handler = self.registry.handler(task["feature"], task["action"])
        if handler is None:
            raise StepError(f"未注册处理器 {task['feature']}.{task['action']}")
        return handler(task, rt) or {}

    def _make_ctx(self, rt: TaskRuntime) -> Context:
        return Context(self.config, log=lambda msg: rt.log(str(msg)))

    def _run_open_game(self, task: dict, rt: TaskRuntime) -> dict:
        from .modules.open_game import OpenGame

        requested = (task.get("payload") or {}).get("login_mode")
        try:
            method = require_login_method(self.config, requested)
        except LoginMethodError as exc:
            raise StepError(str(exc))
        rt.log(f"本次登录方式：{method.label}（{method.id}）"
               + (" · 来自本次启动请求" if requested else " · 来自当前默认配置"))
        rt.progress(10, "连接 MuMu 并启动/接管游戏")
        ctx = self._make_ctx(rt)
        # 每个登录方式绑定自己的渠道包名。用任务副本，避免一次显式指定改动服务默认渠道。
        task_cfg = copy.deepcopy(self.config)
        activate_login_method_config(task_cfg, method)
        ctx.cfg = task_cfg
        ctx.login_mode = method.id
        ctx.should_stop = lambda: self.store.is_cancel_requested(task["id"])
        ctx.ensure_device()
        rt.progress(25, f"打开游戏到稳定主界面（{method.label}）")
        ok = OpenGame(ctx).run()
        if not ok:
            raise StepError("open_game 返回未完成")
        return {
            "success": True, "clicks": ctx.clicks,
            "login_mode": method.id, "login_label": method.label,
            "timings": {"device": getattr(ctx, "device_startup", {}), "open_game": getattr(ctx, "open_game_metrics", {})},
        }

    def _close_adventure_after_task(self, ui: AdventureUI, rt: TaskRuntime) -> dict:
        """所有会打开植物探险界面的任务共用收尾；失败只记警告，不覆盖主任务结果。"""
        try:
            outcome = ui.close_after_task()
        except Exception as exc:
            outcome = {"closed": False, "verified": False, "reason": "cleanup_exception", "error": str(exc)}
        reason = outcome.get("reason")
        if outcome.get("closed") and outcome.get("verified") and outcome.get("home_ready"):
            rt.log("🧹 已关闭植物探险面板，并确认回到稳定主页/地图；后续任务可直接继续。",
                   level="success", data=outcome)
        elif outcome.get("closed") and outcome.get("verified"):
            rt.log("  ⚠ 植物探险面板已关闭，但未确认到稳定主页/地图（可能仍在通讯、过场或有弹窗）；"
                   "收尾不盲点其它控件，后续任务前请先恢复主页。", level="warning", data=outcome)
        elif reason == "adventure_panel_not_open":
            rt.log("  [收尾] 当前不在植物探险面板，无需关闭（未点击任何控件）。", data=outcome)
        else:
            rt.log(f"  ⚠ 植物探险窗口收尾未确认关闭（{reason or 'unknown'}）；未盲点返回键或其它按钮，已保留证据。",
                   level="warning", data=outcome)
        return outcome

    def _run_adventure_scan(self, task: dict, rt: TaskRuntime) -> dict:
        ctx = self._make_ctx(rt)
        rt.progress(2, "连接 MuMu")
        ctx.ensure_device()
        ui = AdventureUI(ctx)
        rt.log("开始只读扫描：只切页签/滚动/截图，不会点击任何【开始】或购买按钮。")
        try:
            result = scan_all(ctx, ui, self.store.catalog, rt)
            rt.progress(96, "写回状态数据库")
            saved = self.store.apply_adventure_scan(result.observations, source="vision_scan")
            reconciled_runs = self.store.reconcile_adventure_runs()
            counts = Counter(o["status"] for o in result.observations)
            label_counts = {STATUS_LABEL.get(k, k): v for k, v in counts.items()}
            attempts_read = sum(1 for o in result.observations if o.get("remaining_attempts") is not None)
            payload = {"counts": dict(counts), "changed": saved["changed"], "warnings": result.warnings,
                       "pages": result.pages, "attempts_read": attempts_read,
                       "reconciled_runs": reconciled_runs}
            rt.log(f"扫描结果：{label_counts}；从实屏读到剩余次数 {attempts_read}/{len(result.observations)} 项；状态/次数有变化 {len(saved['changed'])} 项", level="success")
            if reconciled_runs:
                rt.log("按最新实屏已结束状态关闭过期运行：" + "、".join(f"{x['item_id']}#{x['run_id']}" for x in reconciled_runs),
                       level="info", data={"reconciled_runs": reconciled_runs})
            if saved["changed"]:
                for ch in saved["changed"]:
                    rt.log(f"  {ch['item_id']}：{ch['from']} → {ch['to']}（剩余次数 {ch['attempts']}）")
        finally:
            cleanup = self._close_adventure_after_task(ui, rt)
        payload["screen_cleanup"] = cleanup
        rt.progress(100, "扫描与界面收尾完成")
        return payload

    def _run_signin(self, task: dict, rt: TaskRuntime) -> dict:
        """每日签到：本地同日幂等；底层控制器不认识任何广告/充值/购买按钮。"""
        from .signin.engine import SigninController, SigninError

        tid = task["id"]
        local_date = datetime.now().astimezone().date().isoformat()
        previous = self.store.latest_signin_run()
        if self.store.signin_done_today(local_date):
            rt.log("今日已有签到成功记录或已发出领取动作；同日幂等保护生效，本次不打开面板、不点击任何按钮。",
                   level="success", data={"local_date": local_date, "previous": previous and previous.get("task_id")})
            return {"status": "already_verified", "claimed": False, "local_date": local_date,
                    "skipped_reason": "same_day_guard", "previous_verification": previous and previous.get("verification")}
        self.store.start_signin_run(tid, local_date)
        recorded = False
        try:
            rt.progress(5, "连接设备并读取稳定主页")
            ctx = self._make_ctx(rt)
            ctx.ensure_device()
            rt.progress(15, "实时定位左上角签到入口并观察完整过程")
            controller = SigninController(ctx, log=rt.log, on_progress=lambda p, s: rt.progress(p, s))
            result = controller.run()
            result["local_date"] = local_date
            status = result.get("status")
            if status in ("verified", "already_verified"):
                self.store.update_signin_run(tid, status=status, finished_at=now_iso(), claimed=int(bool(result.get("claimed"))),
                                             verification=result.get("verification", ""), data=result, error="")
                recorded = True
                return result
            self.store.update_signin_run(tid, status="uncertain", finished_at=now_iso(), claimed=int(bool(result.get("claimed"))),
                                         verification=result.get("verification", "unconfirmed"), data=result, error="")
            recorded = True
            raise SigninError(
                "签到动作已发出但未确认为绿勾/红点消失；已保存完整证据并锁定今日不再重复点击。请查看执行流水与截图确认奖励实际状态。"
            )
        except SigninError as exc:
            if not recorded:
                data = getattr(exc, "result", {}) or {}
                data["local_date"] = local_date
                self.store.update_signin_run(tid, status="failed", finished_at=now_iso(), claimed=0,
                                             verification=data.get("verification", "precondition_failed"), data=data, error=str(exc))
            raise
        except Exception as exc:
            if not recorded:
                self.store.update_signin_run(tid, status="failed", finished_at=now_iso(), claimed=0,
                                             verification="error", data={"local_date": local_date}, error=str(exc))
            raise

    def _run_friend_like(self, task: dict, rt: TaskRuntime) -> dict:
        """好友点赞：同日成功/待确认后不重复点；失败留账本，任务终态如实标记。"""
        from .friend_like import FriendLikeController, FriendLikeError

        tid = task["id"]
        local_date = datetime.now().astimezone().date().isoformat()
        previous = self.store.latest_friend_like_run()
        if self.store.friend_like_done_today(local_date):
            rt.log("今日好友点赞已确认完成或已发点击待确认；同日幂等保护生效，本次不打开面板、不点击。",
                   level="success", data={"local_date": local_date, "previous": previous and previous.get("task_id")})
            return {"status": "already_verified", "like_clicked": False, "local_date": local_date,
                    "skipped_reason": "same_day_guard", "previous_verification": previous and previous.get("verification")}
        self.store.start_friend_like_run(tid, local_date)
        controller = None
        recorded = False
        try:
            rt.progress(5, "连接设备并确认当前处于稳定主页")
            ctx = self._make_ctx(rt)
            ctx.ensure_device()
            # 独立按钮自包含：MuMu被关后再点好友点赞，先复用经过实机验证的启动/接管，
            # 不能停在安卓桌面就报“不是主页”让用户再手动点一次。
            from .states import classify
            gray = ctx.frame(force=True)
            rgb = ctx.rgb()
            screen_state, screen_score = classify(ctx.matcher, gray, ctx.threshold, rgb=rgb)
            at_home = screen_state == "home" and screen_score >= ctx.threshold and float(gray.mean()) >= 75.0
            if not at_home:
                rt.log(f"当前是{screen_state}而非稳定游戏主页：先自动启动/接管游戏到主界面（复用OpenGame守卫）。")
                rt.progress(8, "启动/接管游戏到稳定主页")
                from .modules.open_game import OpenGame
                if not OpenGame(ctx).run():
                    raise FriendLikeError("好友点赞前未能启动/接管游戏到稳定主页；未点击日常或点赞相关按钮")
            controller = FriendLikeController(ctx, log=rt.log, on_progress=lambda p, s: rt.progress(p, s))
            result = controller.run()
            result["local_date"] = local_date
            status = result.get("status")
            if status not in ("verified_liked", "already_liked"):
                raise FriendLikeError("好友点赞未得到可确认结果", result=result)
            if not result.get("home_verified"):
                rt.log("⚠ 点赞结果已记录，但未确认回到稳定主页；请查看最后留证，不盲按返回键。", level="warning")
            self.store.update_friend_like_run(
                tid, status=status, finished_at=now_iso(), liked=int(status == "verified_liked"),
                verification=result.get("verification", ""), data=result, error="",
            )
            recorded = True
            return result
        except Exception as exc:
            data = getattr(exc, "result", None) or (controller.result if controller else {}) or {}
            data["local_date"] = local_date
            verification = data.get("verification") or ("click_sent_unconfirmed" if data.get("like_clicked") else "error")
            status = "uncertain" if data.get("like_clicked") else "failed"
            if not recorded:
                self.store.update_friend_like_run(
                    tid, status=status, finished_at=now_iso(), liked=int(bool(data.get("liked_confirmed")) and status == "verified_liked"),
                    verification=verification, data=data, error=str(exc),
                )
            if isinstance(exc, FriendLikeError):
                raise
            raise StepError(f"好友点赞异常：{exc}") from exc

    def _run_courtyard(self, task: dict, rt: TaskRuntime) -> dict:
        """创意庭院签到：只读两种货币数量并返回主页；可重复核对，不需要同日锁。"""
        from .courtyard import CourtyardController, CourtyardError

        tid = task["id"]
        local_date = datetime.now().astimezone().date().isoformat()
        self.store.start_courtyard_run(tid, local_date)
        controller = None
        recorded = False
        try:
            rt.progress(5, "连接设备并确认当前处于稳定主页")
            ctx = self._make_ctx(rt)
            ctx.ensure_device()
            from .states import classify
            gray = ctx.frame(force=True)
            rgb = ctx.rgb()
            screen_state, screen_score = classify(ctx.matcher, gray, ctx.threshold, rgb=rgb)
            at_home = screen_state == "home" and screen_score >= ctx.threshold and float(gray.mean()) >= 75.0
            if not at_home:
                rt.log(f"当前是{screen_state}而非稳定游戏主页：先自动启动/接管游戏到主界面（复用OpenGame守卫）。")
                rt.progress(8, "启动/接管游戏到稳定主页")
                from .modules.open_game import OpenGame
                if not OpenGame(ctx).run():
                    raise CourtyardError("创意庭院签到前未能启动/接管游戏到稳定主页；未点击竞技或创意庭院相关按钮")
            controller = CourtyardController(ctx, log=rt.log, on_progress=lambda p, s: rt.progress(p, s))
            result = controller.run()
            result["local_date"] = local_date
            status = result.get("status")
            if status not in ("verified", "read_ok_home_unverified"):
                raise CourtyardError("创意庭院签到未得到可确认结果", result=result)
            coins = result.get("currencies") or {}
            play = (coins.get("play") or {}).get("value")
            create = (coins.get("create") or {}).get("value")
            self.store.update_courtyard_run(
                tid, status=status, finished_at=now_iso(), play_coin=play, create_coin=create,
                verification=result.get("verification", ""), data=result, error="",
            )
            recorded = True
            if not result.get("home_verified"):
                rt.log("⚠ 货币数量已读取，但未确认回到稳定主页；请查看最后留证", level="warning")
            return result
        except Exception as exc:
            data = getattr(exc, "result", None) or (controller.result if controller else {}) or {}
            data["local_date"] = local_date
            coins = data.get("currencies") or {}
            play = (coins.get("play") or {}).get("value")
            create = (coins.get("create") or {}).get("value")
            if not recorded:
                status = data.get("status") if data.get("status") in ("failed", "uncertain") else "failed"
                self.store.update_courtyard_run(
                    tid, status=status, finished_at=now_iso(), play_coin=play, create_coin=create,
                    verification=data.get("verification") or "error", data=data, error=str(exc),
                )
            if isinstance(exc, CourtyardError):
                raise
            raise StepError(f"创意庭院签到异常：{exc}") from exc

    def _run_adventure_explore(self, task: dict, rt: TaskRuntime) -> dict:
        raw_ids = (task.get("payload") or {}).get("item_ids")
        ids, error = self.validate_explore_ids(raw_ids)
        if error:
            raise StepError("请求校验失败：" + error)
        catalog = self.store.catalog
        by_id = {x["id"]: x for x in catalog["items"]}
        rt.log("用户选择：" + "、".join(f"{i} {by_id[i].get('title') or '占位'}" for i in ids))
        ctx = self._make_ctx(rt)
        rt.progress(2, "连接 MuMu 并定位植物探险")
        ctx.ensure_device()
        ui = AdventureUI(ctx)
        started, started_results = [], []
        try:
            rt.check_cancel()
            ui.ensure_open()
            total = len(ids)
            for idx, item_id in enumerate(ids):
                rt.check_cancel()
                base = 10 + (idx / total) * 82
                rt.progress(base, f"准备 {item_id}（{idx + 1}/{total}）")
                rt.log(f"=== 开始处理 {item_id}（{idx + 1}/{total}）===")
                result = execute_one(ctx, ui, catalog, item_id, rt)
                # 只有最后点完并回到列表确认 exploring 才更新状态；失败不会虚假写成成功。
                after = self.store.mark_exploration_started(item_id)
                result["local_state_after"] = after
                started.append(item_id)
                started_results.append(result)
                rt.log(f"✅ {item_id} 已确认开始探险，剩余次数暂记 {after['remaining_attempts']}，空闲小队 {after['idle_squads']}",
                       level="success", data=result)
        finally:
            cleanup = self._close_adventure_after_task(ui, rt)
        rt.progress(96, "汇总本次执行结果并已收起面板")
        return {"started": started, "results": started_results,
                "idle_squads_estimate": int(self.store.get_meta("idle_squads", "0")), "screen_cleanup": cleanup}

    def _run_coinfarm(self, task: dict, rt: TaskRuntime) -> dict:
        from .coinfarm.controller import CoinfarmController

        cfg = self.config.get("coinfarm", {})
        payload = task.get("payload") or {}
        rounds = payload.get("rounds", cfg.get("rounds_default", 0))
        shutdown_after = payload.get("shutdown_after", False)
        manual_lineup = payload.get("manual_lineup", False)
        manual_confirmed = payload.get("manual_confirmed", False)
        for key in ("shutdown_after", "manual_lineup", "manual_confirmed"):
            if not isinstance(payload.get(key, False), bool):
                raise StepError(f"{key} 必须是布尔值")
        if manual_confirmed and not (manual_lineup and payload.get("resume_of")):
            raise StepError("人工选卡确认状态仅可由探险续跑继承")
        if isinstance(rounds, bool) or not isinstance(rounds, int) or rounds < 0 or rounds > int(cfg.get("rounds_max", 30)):
            raise StepError(f"rounds 必须是 0（连续直到手动停）或 1..{cfg.get('rounds_max', 30)}")
        tid = task["id"]
        self.store.start_coinfarm_run(tid, rounds)
        started_at = now_iso()
        ctx = self._make_ctx(rt)
        controller = None

        def save_checkpoint(partial):
            self.store.update_coinfarm_run(
                tid, status="running", rounds_requested=rounds,
                rounds_completed=partial.get("completed_rounds") or 0,
                coin_balance_before=partial.get("coin_balance_before"),
                coin_balance_after=partial.get("coin_balance_after"),
                coins_gained=partial.get("coins_gained"),
                data=partial, error="",
            )

        try:
            rt.progress(2, "连接 MuMu 并检查游戏画面")
            ctx.ensure_device()
            ctx.should_stop = lambda: self.store.is_cancel_requested(tid)
            # 复现：刷完关机后再次直接点“开始刷金币”，ensure_device只把MuMu拉到
            # 安卓桌面，PvZ进程并不存在；金币控制器假定已在游戏地图/选卡页，最终
            # 报“读不到星系绿点”。这里在进程未运行时复用OpenGame打开并等到稳定主页。
            pkg = self.config["game"]["package"]
            if not str(ctx.adb.pidof(pkg) or "").strip():
                rt.log("检测到PvZ游戏进程未运行：先自动启动游戏并接管到稳定主页，再开始金币工坊。")
                rt.progress(3, "PvZ未运行：自动启动游戏到稳定主页")
                from .modules.open_game import OpenGame
                if not OpenGame(ctx).run():
                    raise StepError("PvZ未运行且OpenGame未能启动到稳定主页；未开始刷金币")
                rt.log("PvZ已启动并到达稳定主页；现在开始金币工坊定位与刷币。", level="success")
            controller = CoinfarmController(
                ctx, self.config, log=rt.log,
                should_stop=lambda: self.store.is_cancel_requested(tid),
                on_progress=lambda p, s: rt.progress(p, s),
                on_checkpoint=save_checkpoint,
            )
            if manual_lineup:
                result = controller.run(rounds=rounds, manual_lineup=True, manual_confirmed=manual_confirmed)
            else:
                result = controller.run(rounds=rounds)
            interrupted_by_planner = self.store.is_preempt_requested(tid)
            result["interrupted_by_planner"] = interrupted_by_planner
            result["shutdown_after"] = shutdown_after
            if (task.get("payload") or {}).get("resume_of"):
                result["resume_of"] = task["payload"]["resume_of"]
            status = ("paused_for_adventure" if interrupted_by_planner else "stopped") if result.get("stopped_by_user") else "completed"
            if interrupted_by_planner:
                result["paused_segment_rounds_completed"] = result.get("completed_rounds", 0)
                rt.log("⏸ 金币工坊已在当前轮稳定结算点暂停，将由探险调度器在完成领取/续排后续跑剩余轮数。", level="warning")
            completed = int(result.get("completed_rounds") or 0)
            # 仅“正常刷完”才自动关机：指定轮数全部完成，或连续模式由用户安全停止。
            # 被探险计划抢占必须保留MuMu给紧接着的领取/续排；异常由except处理，保持现场。
            requested_complete = completed >= rounds if rounds > 0 else bool(result.get("stopped_by_user"))
            should_shutdown = bool(shutdown_after and not interrupted_by_planner and requested_complete)
            if should_shutdown:
                from .device_power import shutdown_mumu, stop_game
                rt.log(f"🧹 已按选项刷完金币（{completed}/{rounds if rounds > 0 else '连续'}轮）：开始关闭游戏和MuMu模拟器…")
                stop_info = stop_game(ctx)
                power_info = shutdown_mumu(self.config, log=rt.log)
                result["auto_shutdown"] = {
                    "requested": True, "attempted": True, "ok": bool(power_info.get("ok")),
                    "game_stop": stop_info, "mumu_shutdown": power_info,
                }
                if power_info.get("ok"):
                    rt.log("✅ 刷金币收尾完成：已请求关闭游戏和MuMu模拟器（官方shutdown指令已接受）。", level="success")
                else:
                    rt.log(f"⚠ 金币已全部完成，但关闭MuMu未确认：{power_info.get('error') or '见运行日志'}；金币结果已保留。", level="warning")
            elif shutdown_after:
                reason = "preempted_by_adventure_planner" if interrupted_by_planner else "stopped_before_requested_rounds"
                result["auto_shutdown"] = {"requested": True, "attempted": False, "ok": False, "skipped": True, "reason": reason}
                if interrupted_by_planner:
                    rt.log("ℹ 本任务勾选了刷完关闭设备，但被探险到期抢占，本次不关闭MuMu；续跑段完成后会再按选项收尾。")
            else:
                result["auto_shutdown"] = {"requested": False, "attempted": False}
            self.store.update_coinfarm_run(
                tid, status=status, finished_at=now_iso(),
                rounds_requested=rounds, rounds_completed=result.get("completed_rounds", 0),
                coin_balance_before=result.get("coin_balance_before"),
                coin_balance_after=result.get("coin_balance_after"),
                coins_gained=result.get("coins_gained"), data=result, error="",
            )
            return result
        except Exception as exc:
            partial = dict(getattr(controller, "last_result", None) or {})
            partial["error"] = str(exc)
            # 异常也要保住已完成轮次、余额和收益；正常用户停止由控制器返回结果，不走这里。
            self.store.update_coinfarm_run(
                tid, status="failed", finished_at=now_iso(), rounds_requested=rounds,
                rounds_completed=partial.get("completed_rounds") or 0,
                coin_balance_before=partial.get("coin_balance_before"),
                coin_balance_after=partial.get("coin_balance_after"),
                coins_gained=partial.get("coins_gained"), data=partial, error=str(exc),
            )
            # TaskWorker 的失败分支用它把已完成轮次/收益写入任务结果，页面仍可展示真实进度。
            try:
                exc.partial_result = partial
            except Exception:
                pass
            try:
                ctx.save_shot("coinfarm_task_failed")
            except Exception:
                pass
            raise

    def _run_adventure_claim(self, task: dict, rt: TaskRuntime) -> dict:
        """预测到期奖励 → 只定位命中项 → 直接点紫色【完成探险】→ 回写次数/小队。"""
        from .adventure.reward_claim import ClaimError, build_claim_plan, claim_completed_item

        tid = task["id"]
        catalog = self.store.catalog
        by_id = {x["id"]: x for x in catalog["items"]}
        self.store.start_adventure_claim_run(tid, "predict")
        result = {"method": "history_time_prediction", "mode": "predict", "fallback_scan": False,
                  "claimed": [], "reconciled": [], "skipped": []}
        ctx = None
        ui = None
        try:
            def plan_now():
                return build_claim_plan(self.store.adventure_state_map(), catalog, self.store.list_tasks(limit=500))

            def log_plan(plan, title):
                rt.log(f"【{title}】本地时间 {plan['generated_at']}；无设备扫描的快速预测")
                for r in plan["items"]:
                    tail = ""
                    if r.get("expected_ready_at"):
                        tail = f"；预计完成 {r['expected_ready_at']}"
                        if r.get("predicted_due"):
                            tail += "（已到期，可能可领）"
                        else:
                            tail += f"（还差约{int(r.get('seconds_remaining') or 0)}秒）"
                    rt.log(f"  {r['item_id']} {r['title']}：{r['status']}，开始来源={r['origin']}，预测={r['prediction']}{tail}",
                           data={"item_id": r["item_id"], "prediction": r["prediction"],
                                 "expected_ready_at": r.get("expected_ready_at")})

            rt.progress(4, "按历史探险时间预测可能已完成的奖励")
            plan = plan_now()
            result["plan_before"] = plan
            log_plan(plan, "时间账本")
            if plan["fallback_required"]:
                result["fallback_scan"] = True
                result["mode"] = "fallback_full_scan_then_claim"
                rt.log("最近/存在非本系统启动或无法计时的探险，按保守策略先全量只读扫描复核：" + "；".join(plan["fallback_reasons"]),
                       level="warning")
                ctx = self._make_ctx(rt)
                rt.progress(8, "来源未知：回退全量扫描植物探险面板")
                ctx.ensure_device()
                ui = AdventureUI(ctx)
                scan = scan_all(ctx, ui, catalog, rt)
                saved = self.store.apply_adventure_scan(scan.observations, source="claim_fallback_scan")
                result["fallback_scan_changes"] = saved["changed"]
                plan = plan_now()
                result["plan_after_scan"] = plan
                log_plan(plan, "全量扫描后")
                # 扫描后的屏幕状态为准：只领取真实 completed 的行，不再依据未知来源计时。
                candidates = [dict(r, prediction="observed_completed") for r in plan["items"] if r["status"] == "completed"]
            else:
                candidates = list(plan["due_candidates"])
            result["candidates"] = [{"item_id": r["item_id"], "title": r["title"],
                                      "prediction": r["prediction"], "expected_ready_at": r.get("expected_ready_at")}
                                     for r in candidates]
            if not candidates:
                upcoming = plan.get("upcoming") or []
                if upcoming:
                    nxt = upcoming[0]
                    rt.log(f"快速预测：暂无到期可领；下一项 {nxt['item_id']} {nxt['title']} 预计还有约{int(nxt.get('seconds_remaining') or 0)}秒。"
                           "本次未遍历、未点击任何按钮。", level="success")
                else:
                    rt.log("快速预测：当前没有已知待领取或到期项目；本次未遍历、未点击任何按钮。", level="success")
                result["upcoming"] = [{"item_id": r["item_id"], "title": r["title"],
                                        "seconds_remaining": r.get("seconds_remaining"),
                                        "expected_ready_at": r.get("expected_ready_at")} for r in upcoming]
                result["claimed_ids"] = []
                result["reconciled_ids"] = []
                self.store.update_adventure_claim_run(
                    tid, status="completed", finished_at=now_iso(), mode=result["mode"],
                    claimed_count=0, reconciled_count=0, data=result, error="",
                )
                rt.progress(100, "无需领取；未遍历面板")
                return result

            if ctx is None:
                ctx = self._make_ctx(rt)
                rt.progress(10, f"连接设备并定位 {len(candidates)} 个可能已完成的位置")
                ctx.ensure_device()
                ui = AdventureUI(ctx)
            rt.progress(14, "打开植物探险面板")
            ui.ensure_open()
            total = len(candidates)
            for idx, cand in enumerate(candidates):
                rt.check_cancel()
                item_id = cand["item_id"]
                base = 15 + idx / total * 78
                rt.progress(base, f"快速定位并领取 {item_id}（{idx + 1}/{total}）")
                rt.log(f"=== 处理预测到期项 {item_id} {cand['title']}（{idx + 1}/{total}）===")
                outcome = claim_completed_item(ctx, ui, catalog, item_id, rt)
                if outcome["outcome"] == "claimed":
                    local = self.store.mark_adventure_claimed(
                        item_id, source="claim_verified",
                        evidence={"task_id": tid, "button": outcome.get("button"), "ad_watched": False},
                        observed_remaining_attempts=outcome.get("observed_remaining_attempts"),
                    )
                    result["claimed"].append({**outcome, "local_state": local})
                    remaining_note = (f"实屏回读剩余次数{local.get('remaining_attempts')}" if local.get("remaining_attempts_source") == "screen_ocr"
                                      else f"实屏次数未读清，暂按本地扣减记{local.get('remaining_attempts')}（下次扫描纠正）")
                    rt.log(f"已直接领取 {item_id} {outcome['title']}；本地写回终态 {local.get('status')}、{remaining_note}、空闲小队{local.get('idle_squads')}，未观看广告",
                           level="success", data={"item_id": item_id, "claimed": True})
                elif outcome["outcome"] in ("already_available", "already_exhausted"):
                    reason = ("预测到期但实屏已是紫色开始，可能已由用户在外部领取"
                              if outcome["outcome"] == "already_available"
                              else "预测到期但实屏显示探险次数耗尽，可能已由用户在外部领取最后一次")
                    local = self.store.mark_adventure_claimed(
                        item_id, source="claim_reconciled",
                        evidence={"task_id": tid, "reason": reason},
                        observed_remaining_attempts=outcome.get("observed_remaining_attempts"),
                    )
                    result["reconciled"].append({**outcome, "local_state": local})
                    rt.log(f"预测到期项 {item_id} 实屏已是终态{outcome.get('observed_status')}：可能已被外部领取；未重复点击，已按实屏剩余次数{local.get('remaining_attempts')}对账/释放小队",
                           level="warning")
                elif outcome["outcome"] == "not_ready_yet":
                    result["skipped"].append(outcome)
                    rt.log(f"预测到期项 {item_id} 实屏仍是探险中（可能计时边界或游戏时间稍慢）；不点击，保留探索状态。",
                           level="warning")
            result["claimed_ids"] = [x["item_id"] for x in result["claimed"]]
            result["reconciled_ids"] = [x["item_id"] for x in result["reconciled"]]
            touched = result["claimed_ids"] + result["reconciled_ids"]
            if touched:
                result["reconciled_runs"] = self.store.reconcile_adventure_runs(item_ids=touched)
            result["skipped_ids"] = [x["item_id"] for x in result["skipped"]]
            result["ad_watched"] = False
            stopped = self.store.is_cancel_requested(tid)
            final_status = "stopped" if stopped else "completed"
            self.store.update_adventure_claim_run(
                tid, status=final_status, finished_at=now_iso(), mode=result["mode"],
                claimed_count=len(result["claimed"]), reconciled_count=len(result["reconciled"]),
                data=result, error="",
            )
            rt.progress(100, "奖励领取流程完成")
            rt.log(
                f"领取结果：真正领取 {len(result['claimed'])} 项，外部已领对账 {len(result['reconciled'])} 项，"
                f"仍需等待 {len(result['skipped'])} 项；"
                f"未观看任何广告", level="success", data={"claimed_ids": result["claimed_ids"], "reconciled_ids": result["reconciled_ids"]},
            )
            return result
        except Exception as exc:
            status = "stopped" if isinstance(exc, TaskCancelled) else "failed"
            self.store.update_adventure_claim_run(
                tid, status=status, finished_at=now_iso(),
                claimed_count=len(result.get("claimed", [])), reconciled_count=len(result.get("reconciled", [])),
                data=result, error=str(exc),
            )
            raise
        finally:
            if ui is not None:
                result["screen_cleanup"] = self._close_adventure_after_task(ui, rt)
                try:
                    self.store.update_adventure_claim_run(tid, data=result)
                except Exception:
                    pass

    # ------------------------------------------------------------ read model

    def overview(self) -> dict:
        catalog = self.store.catalog
        states = self.store.adventure_state_map()
        worlds_by_id = {w["id"]: w for w in catalog["worlds"]}
        tabs = {t["index"]: t for t in catalog["tabs"]}
        items = []
        worlds = []
        for w in sorted(catalog["worlds"], key=lambda x: x["order"]):
            wit = []
            for raw in sorted([x for x in catalog["items"] if x["world_id"] == w["id"]], key=lambda x: x["world_slot"]):
                st = states.get(raw["id"], {})
                status = st.get("status", raw["initial"]["status"])
                attempts = st.get("remaining_attempts", raw["initial"].get("attempts"))
                item = {
                    "id": raw["id"],
                    "ordinal": raw["ordinal"],
                    "world_id": w["id"],
                    "world_name": w["name"],
                    "world_theme": w.get("theme", ""),
                    "tab": raw["tab"],
                    "tab_label": tabs[raw["tab"]]["label"],
                    "world_slot": raw["world_slot"],
                    "stage": raw.get("stage"),
                    "title": raw.get("title") or f"{w['name']} · 位置 {raw['world_slot']}（详情待补）",
                    "confirmed_title": bool(raw.get("title")),
                    "display_name": raw.get("name") or f"植物 #{raw['ordinal']:02d}（名称待确认）",
                    "name": raw.get("name"),
                    "name_confirmed": bool(raw.get("name")),
                    "duration": raw.get("duration"),
                    "duration_seconds": raw.get("duration_seconds"),
                    "requirement": raw.get("requirement"),
                    "note": raw.get("note"),
                    "icon": raw.get("icon"),
                    "icon_url": "/" + raw["icon"] if raw.get("icon") else None,
                    "status": status,
                    "status_label": STATUS_LABEL.get(status, status),
                    "remaining_attempts": attempts,
                    "observed_at": st.get("observed_at"),
                    "source": st.get("source"),
                    "details": st.get("details", {}),
                    "selectable": status == "available" and (attempts is None or attempts > 0),
                }
                items.append(item)
                wit.append(item)
            worlds.append({
                "id": w["id"], "order": w["order"], "name": w["name"], "tab": w["tab"],
                "tab_label": tabs[w["tab"]]["label"], "theme": w.get("theme", ""), "items": wit,
            })
        counts = Counter(x["status"] for x in items)
        summary = {
            "total": len(items),
            **{k: int(counts.get(k, 0)) for k in ("available", "exploring", "completed", "exhausted", "locked", "unknown")},
            "icons": sum(1 for x in items if x.get("icon")),
            "placeholders": sum(1 for x in items if not x.get("icon")),
            "worlds": len(worlds), "tabs": len(catalog["tabs"]),
        }
        try:
            last_sync = json.loads(self.store.get_meta("last_sync", "{}"))
        except Exception:
            last_sync = {}
        idle = int(self.store.get_meta("idle_squads", "0"))
        total_squads = int(self.store.get_meta("total_squads", "4"))
        active = self.store.active_task()
        coinfarm_latest = self.store.latest_coinfarm_run()
        if coinfarm_latest and isinstance(coinfarm_latest.get("data"), dict):
            data = coinfarm_latest["data"]
            coinfarm_latest["rounds"] = data.get("rounds", [])
            coinfarm_latest["elapsed_seconds"] = data.get("elapsed_seconds")
            coinfarm_latest["exit"] = data.get("exit", {})
        from .adventure.reward_claim import build_claim_plan
        claim_plan = build_claim_plan(states, catalog, self.store.list_tasks(limit=500))
        claim_plan["latest_run"] = self.store.latest_adventure_claim()
        claim_plan["history"] = self.store.list_adventure_claims(limit=5)
        today_local = datetime.now().astimezone().date().isoformat()
        signin_info = {
            "latest_run": self.store.latest_signin_run(),
            "history": self.store.list_signin_runs(limit=8),
            "today": today_local,
            "today_done": self.store.signin_done_today(today_local),
        }
        friend_like_info = {
            "latest_run": self.store.latest_friend_like_run(),
            "history": self.store.list_friend_like_runs(limit=8),
            "today": today_local,
            "today_done": self.store.friend_like_done_today(today_local),
        }
        courtyard_history = self.store.list_courtyard_runs(limit=8)
        previous_coin = None
        for run in reversed(courtyard_history):
            play, create = run.get("play_coin"), run.get("create_coin")
            if play is not None and create is not None:
                if previous_coin is not None:
                    run["delta"] = {"play": int(play) - previous_coin["play"],
                                    "create": int(create) - previous_coin["create"],
                                    "from_task": previous_coin["task_id"]}
                else:
                    run["delta"] = None
                previous_coin = {"play": int(play), "create": int(create), "task_id": run["task_id"]}
            else:
                run["delta"] = None
        courtyard_info = {
            "latest_run": courtyard_history[0] if courtyard_history else None,
            "history": courtyard_history,
            "today": today_local,
        }
        login_info = self.login_options()
        return {
            "ok": True,
            "version": __version__,
            "environment": {
                "mumu_found": bool(self.mumu_paths),
                "mumu_manager": (self.mumu_paths or {}).get("manager", ""),
                "login_mode": login_info["login_mode"],
                "default_login_mode": login_info["default_login_mode"],
                "login_methods": login_info["methods"],
                "login_error": login_info["error"],
            },
            "generated_at": now_iso(),
            "features": [s.as_dict() for s in self.registry.specs()],
            "adventure": {
                "summary": summary, "worlds": worlds, "items": items,
                "idle_squads": idle, "total_squads": total_squads,
                "last_sync": last_sync,
                "reward_claim": claim_plan,
                "notes": [
                    "植物实名已由用户确认；40项均已解锁。月球基地：adv-039宇宙豌豆射手（第3天）、adv-040重力树（第8天）。",
                    "剩余次数优先取最近全量扫描或领奖后同一实屏数字（本地字形识别）；读不清才保留旧值/回退并标注来源。出发时次数不立即减少，领奖后不再盲信旧值减一。",
                    "探险状态由每次全量扫描复核；空闲小队 = 总小队 − 探险中 − 已完成待领取。",
                    "奖励领取先按本系统记录的启动时间+时长预测到期项，只访问命中位置；来源不明才回退全量扫描；全程不观看广告。",
                ],
            },
            "active_task": active,
            "tasks": self.store.list_tasks(limit=15),
            "signin": signin_info,
            "friend_like": friend_like_info,
            "courtyard": courtyard_info,
            "log_retention": self.log_retention_state,
            "update": self.update_status(),
            "adventure_planning": self.adventure_plan_payload(),
            "coinfarm": {
                "latest_run": coinfarm_latest,
                "history": self.store.list_coinfarm_runs(limit=6),
                "timing": self.coinfarm_timing(),
                "defaults": {
                    "rounds_default": self.config.get("coinfarm", {}).get("rounds_default", 0),
                    "rounds_max": self.config.get("coinfarm", {}).get("rounds_max", 500),
                    "plants_per_round": len(self.config.get("coinfarm", {}).get("cells", [])),
                },
            },
        }
