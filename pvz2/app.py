"""应用服务：把设备能力、功能注册表、SQLite 与串行任务队列装配起来。"""

from __future__ import annotations

import json
import os
import threading
import time
from collections import Counter
from datetime import datetime

from .adventure.executor import execute_one
from .adventure.navigator import AdventureUI
from .adventure.scanner import STATUS_LABEL, scan_all
from .context import Context
from .errors import StepError
from .framework.registry import ActionSpec, FeatureRegistry, FeatureSpec
from .framework.runtime import TaskCancelled, TaskRuntime, TaskWorker
from .framework.store import Store, now_iso
from .log_retention import clean_logs, normalized_policy, report_summary

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class AppService:
    def __init__(self, db_path: str | None = None, *, start_worker: bool = True, logger=print):
        self.store = Store(db_path) if db_path else Store()
        self.logger = logger
        with open(os.path.join(ROOT, "config.json"), encoding="utf-8-sig") as f:
            self.config = json.load(f)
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
        if start_worker:
            self.worker.start()
            self._start_log_maintenance()

    def close(self):
        self._maintenance_stop.set()
        if self._maintenance_thread is not None:
            self._maintenance_thread.join(timeout=2.0)
        self.worker.stop()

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

    # ------------------------------------------------------------ registration

    def _register_features(self):
        r = self.registry
        r.register(
            FeatureSpec(
                id="coinfarm", name="金币工坊", tagline="任意世界自动定位 · 空卡组自动重选 · 变身原始向日葵金币流",
                description="从任意世界读18页星系绿点索引走最短路线到功夫世界、找第18天；卡组为空或错误时自动清空并慢滚识别选原始向日葵→变身茄子→白萝卜，补满8槽。操作解锁后单条ADB脚本以18ms节奏连续种三列15株灰色复制体并立即开战，约1秒；扩展划屏至x=1340收集到金币读数稳定、暂停重开循环，结束安全返回功夫世界地图。",
                status="ready", icon="coins", accent="#ffd05a", order=5,
                actions=(ActionSpec("run", "开始刷金币", "可指定轮数；rounds=0 表示连续循环直到请求停止。"),),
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
                ),
            ),
            {"scan": self._run_adventure_scan, "explore": self._run_adventure_explore, "claim": self._run_adventure_claim},
        )
        r.register(
            FeatureSpec(
                id="game", name="设备与游戏", tagline="启动 / 接管游戏到稳定主界面",
                description="调用已实机验证的启动守卫：自动处理登录页、公告等每日弹窗与加载。",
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
                id="friend_like", name="好友点赞", tagline="已预留任务位，下一步接入",
                description="后续把好友面板识别和一键点赞改成新任务接口，网页只需增加一个可执行动作卡，不必改后端核心。",
                status="planned", icon="heart", accent="#b9a2ff", order=40,
            )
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

        rt.progress(10, "连接 MuMu 并启动/接管游戏")
        ctx = self._make_ctx(rt)
        ctx.ensure_device()
        rt.progress(25, "打开游戏到稳定主界面")
        ok = OpenGame(ctx).run()
        if not ok:
            raise StepError("open_game 返回未完成")
        return {
            "success": True, "clicks": ctx.clicks,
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
            counts = Counter(o["status"] for o in result.observations)
            label_counts = {STATUS_LABEL.get(k, k): v for k, v in counts.items()}
            rt.log(f"扫描结果：{label_counts}；状态有变化 {len(saved['changed'])} 项", level="success")
            if saved["changed"]:
                for ch in saved["changed"]:
                    rt.log(f"  {ch['item_id']}：{ch['from']} → {ch['to']}（剩余次数 {ch['attempts']}）")
            payload = {"counts": dict(counts), "changed": saved["changed"], "warnings": result.warnings,
                       "pages": result.pages}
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
        rounds = (task.get("payload") or {}).get("rounds", cfg.get("rounds_default", 0))
        if isinstance(rounds, bool) or not isinstance(rounds, int) or rounds < 0 or rounds > int(cfg.get("rounds_max", 30)):
            raise StepError(f"rounds 必须是 0（连续直到手动停）或 1..{cfg.get('rounds_max', 30)}")
        tid = task["id"]
        prev_balance = None
        for row in self.store.list_coinfarm_runs(limit=20):
            if row.get("coin_balance_after") is not None:
                prev_balance = int(row["coin_balance_after"])
                break
        self.store.start_coinfarm_run(tid, rounds)
        started_at = now_iso()
        ctx = self._make_ctx(rt)
        try:
            rt.progress(2, "连接 MuMu 并检查游戏画面")
            ctx.ensure_device()
            controller = CoinfarmController(
                ctx, self.config, log=rt.log,
                should_stop=lambda: self.store.is_cancel_requested(tid),
                on_progress=lambda p, s: rt.progress(p, s),
                starting_balance=prev_balance,
            )
            result = controller.run(rounds=rounds)
            status = "stopped" if result.get("stopped_by_user") else "completed"
            self.store.update_coinfarm_run(
                tid, status=status, finished_at=now_iso(),
                rounds_requested=rounds, rounds_completed=result.get("completed_rounds", 0),
                coin_balance_before=result.get("coin_balance_before"),
                coin_balance_after=result.get("coin_balance_after"),
                coins_gained=result.get("coins_gained"), data=result, error="",
            )
            return result
        except Exception as exc:
            self.store.update_coinfarm_run(tid, status="failed", finished_at=now_iso(), error=str(exc))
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
                    )
                    result["claimed"].append({**outcome, "local_state": local})
                    rt.log(f"已直接领取 {item_id} {outcome['title']}；本地写回 available、剩余次数{local.get('remaining_attempts')}、空闲小队{local.get('idle_squads')}，未观看广告",
                           level="success", data={"item_id": item_id, "claimed": True})
                elif outcome["outcome"] == "already_available":
                    local = self.store.mark_adventure_claimed(
                        item_id, source="claim_reconciled",
                        evidence={"task_id": tid, "reason": "预测到期但实屏已是紫色开始，可能已由用户在外部领取"},
                    )
                    result["reconciled"].append({**outcome, "local_state": local})
                    rt.log(f"预测到期项 {item_id} 实屏已是可开始：可能已被外部领取；未重复点击，已对账次数/空闲小队（+1小队）",
                           level="warning")
                elif outcome["outcome"] == "not_ready_yet":
                    result["skipped"].append(outcome)
                    rt.log(f"预测到期项 {item_id} 实屏仍是探险中（可能计时边界或游戏时间稍慢）；不点击，保留探索状态。",
                           level="warning")
            result["claimed_ids"] = [x["item_id"] for x in result["claimed"]]
            result["reconciled_ids"] = [x["item_id"] for x in result["reconciled"]]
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
        return {
            "ok": True,
            "generated_at": now_iso(),
            "features": [s.as_dict() for s in self.registry.specs()],
            "adventure": {
                "summary": summary, "worlds": worlds, "items": items,
                "idle_squads": idle, "total_squads": total_squads,
                "last_sync": last_sync,
                "reward_claim": claim_plan,
                "notes": [
                    "植物实名已由用户确认；40项均已解锁。月球基地：adv-039宇宙豌豆射手（第3天，剩2次）、adv-040重力树（第8天，剩5次）。",
                    "剩余次数来自 2026-12-16 实机逐行盘点；实机确认出发后次数不立即减少，因此开始动作不擅自扣减次数。",
                    "探险状态由每次全量扫描复核；空闲小队 = 总小队 − 探险中 − 已完成待领取。",
                    "奖励领取先按本系统记录的启动时间+时长预测到期项，只访问命中位置；来源不明才回退全量扫描；全程不观看广告。",
                ],
            },
            "active_task": active,
            "tasks": self.store.list_tasks(limit=15),
            "signin": signin_info,
            "log_retention": self.log_retention_state,
            "coinfarm": {
                "latest_run": coinfarm_latest,
                "history": self.store.list_coinfarm_runs(limit=6),
                "defaults": {
                    "rounds_default": self.config.get("coinfarm", {}).get("rounds_default", 0),
                    "rounds_max": self.config.get("coinfarm", {}).get("rounds_max", 500),
                    "plants_per_round": len(self.config.get("coinfarm", {}).get("cells", [])),
                },
            },
        }
