"""功夫世界第18天「金币工坊」实机流程控制器。

已实测的关键时序（MuMu 1920×1080）：
    选植物点【开始战斗】→ 约 7.3 秒出现可种植提示条
    一次 ADB shell 内按配置节奏「点灰色变身原始向日葵卡 → 点格子」×15
    → 脚本末尾立即点右上【开始战斗】，复核按钮和准备提示的过渡
    → 约 3 秒后整片阳光/金币爆发
    → 按完整路径划屏，复核右下角金币读数直到稳定或消失
    → 立刻暂停；循环时【重新开始】→ 通关提示【继续】→ 回到选植物（卡组保留）
    → 结束时暂停菜单【返回地图】→ 退出确认【退出关卡】回功夫世界地图。
"""

from __future__ import annotations

import math
import os
import time
from datetime import datetime
from typing import Callable

import numpy as np
from PIL import Image

from ..errors import StepError
from ..context import ROOT
from ..popups import find_close_controls
from .vision import CoinfarmVision


class CoinfarmError(StepError):
    pass


class TriggerMissedError(CoinfarmError):
    """开战已进入普通战斗，但首轮扫币完全没有金币入账；可安全重开本轮。"""

    pass


class CoinfarmGameGoneError(CoinfarmError):
    """游戏进程已退出（崩溃或被关闭），可重新打开后继续尝试。"""

    pass


class CoinfarmInterruptedError(CoinfarmError):
    """用户切出/误触模拟器，游戏进程仍在但已不在前台；不得继续盲点。"""

    pass


class CoinfarmWorldLockedError(CoinfarmError):
    """目标功夫世界在当前账号尚未解锁，金币工坊无法执行。"""

    pass


class SeedNotFoundError(CoinfarmError):
    """已扫完整个选卡列表仍未找到所需植物；调用方负责安全退回主世界。"""

    pass


class _StopRequested(Exception):
    """内部控制流：当前处于可立即返回地图的安全点，停止本轮/重试。"""


def plan_galaxy_route(start: int, target: int = 3, count: int = 18) -> dict:
    """在首尾相接的星系18页里选较短方向；返回动作序列（仅规划，不触碰设备）。"""
    if not (0 <= start < count and 0 <= target < count):
        raise ValueError("world index out of range")
    plus = (target - start) % count     # 手指从右往左划：索引+1
    minus = (start - target) % count    # 手指从左往右划：索引-1
    direction = "plus" if plus <= minus else "minus"
    needed = plus if direction == "plus" else minus
    indices = [start]
    cur = start
    for _ in range(needed):
        cur = (cur + 1) % count if direction == "plus" else (cur - 1) % count
        indices.append(cur)
    return {"direction": direction, "steps": needed, "indices": indices,
            "plus_steps": plus, "minus_steps": minus}


class CoinfarmController:
    def __init__(self, ctx, cfg: dict, *, log: Callable | None = None,
                 should_stop: Callable[[], bool] | None = None,
                 on_progress: Callable | None = None,
                 starting_balance: int | None = None,
                 on_checkpoint: Callable | None = None):
        self.ctx = ctx
        self.app_cfg = cfg
        self.cfg = cfg.get("coinfarm", {})
        self.ui = self.cfg["ui"]
        self.vision = CoinfarmVision()
        self.package = str((cfg.get("game") or {}).get("package") or "")
        base_log = log or ctx.log

        def emit(message, level="info", data=None):
            try:
                base_log(message, level=level, data=data)
            except TypeError:
                base_log(message)

        self.log = emit
        self.should_stop = should_stop or (lambda: False)
        self.on_progress = on_progress or (lambda p, s: None)
        self.on_checkpoint = on_checkpoint or (lambda result: None)
        # starting_balance 仅保留为旧调用兼容参数，绝不再拿历史账本当本次起点。
        # 每次 run 开始都会先回主世界地图，实时 OCR 顶部余额并重置 last_known_balance。
        self.last_known_balance: int | None = None
        self.run_baseline: int | None = None
        self.in_pause_menu = False
        self.round_deadline: float | None = None
        self.round_no: int = 0
        self.last_result: dict | None = None
        self._records: list[dict] = []
        self._completed = 0
        self._lineup_info: dict = {"prepared": False, "reused_saved": False, "filled_count": 0}
        self._deck_checked = False
        self._detected_sun_cost: int | None = None
        self._exit_info: dict = {}
        self._stopped_by_user = False
        self._run_t0 = time.monotonic()
        self._requested_rounds = 0
        self._crash_recoveries = 0
        self._stop_checks_suspended = False

    # ------------------------------------------------------------ primitives

    def frame(self):
        self.ctx.frame(force=True)
        self.ctx.check_resolution(self.ctx._gray)
        return self.ctx.rgb().copy()

    def _tap(self, x, y, why=""):
        self._assert_game_active()
        self.ctx.adb.tap(int(x), int(y))

    def _shell(self, script: str, timeout=40):
        return self.ctx.adb.run(["shell", script], timeout=timeout)

    def _swipe(self, x1, y1, x2, y2, ms):
        self._shell(f"input swipe {int(x1)} {int(y1)} {int(x2)} {int(y2)} {int(ms)}", timeout=15)

    def _save(self, tag: str, *, rgb=None) -> str:
        try:
            if rgb is not None:
                # 原始 RGBA 截屏路径没有缓存 PNG。另调 screencap 可能已经是下一帧。
                folder = os.path.join(ROOT, "logs", "shots")
                os.makedirs(folder, exist_ok=True)
                path = os.path.join(folder, f"{time.strftime('%Y%m%d_%H%M%S')}_{tag}.png")
                Image.fromarray(rgb).save(path, compress_level=1)
                return path
            return self.ctx.save_shot(tag)
        except Exception:
            return ""

    # ---------------------------------------------------------- safety helpers

    def _raise_if_stop(self):
        if not self._stop_checks_suspended and self.should_stop():
            raise _StopRequested("用户请求停止金币工坊")

    def _assert_game_active(self):
        """区分游戏崩溃与用户切出；对没有设备方法的离线假对象保持兼容。"""
        adb = getattr(self.ctx, "adb", None)
        focus_fn = getattr(adb, "current_focus", None)
        if not self.package or not callable(focus_fn):
            return
        focus = ""
        try:
            focus = str(focus_fn() or "")
        except Exception:
            # 查询失败交给后续截图/OCR 的既有超时处理，不凭一次查询误判崩溃。
            return
        if self.package in focus:
            return
        unknown_focus = focus.strip().lower() in ("", "null", "none", "unknown")
        pid = ""
        pidof = getattr(adb, "pidof", None)
        if callable(pidof):
            try:
                pid = str(pidof(self.package) or "").strip()
            except Exception:
                if unknown_focus:
                    return
                pid = ""
        # MuMu 隐藏窗口时可能拿不到焦点名。只有进程也确认消失才走重开，
        # 否则人工选卡期间会因一次未知焦点被打断。
        if unknown_focus and (pid or not callable(pidof)):
            return
        if not pid:
            raise CoinfarmGameGoneError(
                f"检测到游戏进程已退出（崩溃或被关闭），当前焦点={focus or '未知'}"
            )
        raise CoinfarmInterruptedError(
            "用户中断/离开游戏：游戏仍在运行但已不在前台（可能手动切出或误触了模拟器）；"
            f"已停止操作并保留现场，当前焦点={focus or '未知'}"
        )

    def _build_result(self) -> dict:
        before = self.run_baseline
        after = self.last_known_balance
        return {
            "world": "功夫世界", "level": 18,
            "lineup": dict(self._lineup_info),
            "requested_rounds": self._requested_rounds,
            "completed_rounds": self._completed,
            "stopped_by_user": self._stopped_by_user,
            "rounds": list(self._records),
            "elapsed_seconds": round(time.monotonic() - self._run_t0, 2),
            "coin_balance_before": before,
            "coin_balance_after": after,
            "coins_gained": (after - before) if after is not None and before is not None else None,
            "baseline_source": "main_world_map_live_ocr_at_run_start",
            "deck_checked_once_at_start": self._deck_checked,
            "exit": dict(self._exit_info),
            "crash_recoveries": self._crash_recoveries,
        }

    def _checkpoint(self) -> dict:
        """把当前已完成轮次/余额做成可落库快照；异常失败也保留真实成果。"""
        result = self._build_result()
        self.last_result = result
        try:
            self.on_checkpoint(dict(result))
        except Exception as exc:
            self.log(f"  ⚠ 保存金币任务阶段进度失败：{exc}", level="warning")
        return result

    def _sync_balance_after_crash(self):
        """重开游戏回到地图后以地图顶部实时余额对账，不改写本次原始基线。"""
        reading, _ = self._read_map_balance_checked()
        if reading is None or reading.value is None:
            self.log(
                "  ⚠ 游戏重新打开后主世界顶部金币暂未识别；保留上次已验证余额，后续读数会自然累计对账",
                level="warning",
            )
            return None
        old = self.last_known_balance
        self.last_known_balance = int(reading.value)
        if self.run_baseline is None:
            self.run_baseline = int(reading.value)
        self.log(
            f"  ♻ 游戏重开后余额对账：主世界实读 {reading.text}（{reading.value}），"
            f"崩溃前记账余额 {old if old is not None else '未知'}",
            level="success",
        )
        return reading

    def _read_map_balance_checked(self, *, minimum: int | None = None,
                                  expected: int | None = None,
                                  tries: int | None = None):
        """读取地图顶部金币；短暂重试吸收过渡帧，拒绝明显缺位/不合理的部分读数。"""
        tries = int(self.cfg.get("map_balance_read_retries", 10)) if tries is None else tries
        interval = float(self.cfg.get("map_balance_read_interval_seconds", 0.18))
        last = None
        rgb = None
        first_ok = None
        for i in range(max(1, tries)):
            self._raise_if_stop()
            self._assert_game_active()
            rgb = self.frame()
            reading = self.vision.read_map_balance(rgb)
            last = reading
            if reading.value is not None and (minimum is None or reading.value >= minimum):
                if expected is None or reading.value == expected:
                    return reading, rgb
                if first_ok is None:
                    first_ok = (reading, rgb)
            if i + 1 < tries:
                time.sleep(interval)
        if first_ok is not None:
            return first_ok
        return last, rgb

    def _refresh_run_baseline(self):
        """本次运行的唯一统计起点：必须在主世界地图上实时读到金币。"""
        reading, _ = self._read_map_balance_checked()
        if reading is None or reading.value is None:
            shot = self._save("coinfarm_map_balance_unreadable")
            raise CoinfarmError(
                f"无法实时读取主世界地图顶部金币余额（读数={getattr(reading, 'text', '')!r}），"
                f"本次不沿用历史余额也不开始统计；现场：{shot}"
            )
        self.run_baseline = int(reading.value)
        self.last_known_balance = int(reading.value)
        self.log(
            f"  💰 本次起始金币余额（主世界地图实时读取，已重置统计）：{reading.text}"
            f"（{reading.value}）",
            level="success", data={"starting_balance": reading.value, "text": reading.text},
        )
        return reading

    def _wait_for(self, predicate, timeout: float, desc: str, interval: float = 0.38):
        deadline = time.monotonic() + timeout
        rgb = None
        while True:
            self._raise_if_stop()
            self._assert_game_active()
            rgb = self.frame()
            if predicate(rgb):
                return rgb
            if time.monotonic() >= deadline:
                shot = self._save("coinfarm_wait_timeout")
                raise CoinfarmError(f"等待「{desc}」超时 {timeout:.0f}s；现场：{shot}")
            time.sleep(interval)

    def _is_loss_screen(self, rgb) -> bool:
        return float(self.vision.gray(rgb).mean()) < 35.0

    def _is_real_continue_prompt(self, rgb) -> bool:
        """“继续”只认通关提示，排除选植物界面中恰好呈紫色的植物卡片。"""
        return self.vision.has_continue_prompt(rgb)

    def _tap_continue_when_settled(self, timeout: float, desc: str):
        """提示出现只代表进入过渡；奶油色弹窗、按钮和触控层稳定后再点，防触摸穿透开详情。"""
        rgb = self._wait_for(self._is_real_continue_prompt, timeout, desc, interval=0.2)
        time.sleep(float(self.cfg.get("continue_settle_seconds", 0.6)))
        self._raise_if_stop()
        self._assert_game_active()
        rgb = self.frame()
        if self._is_real_continue_prompt(rgb):
            self._tap(*self.ui["continue"], why="提示稳定后点击继续")
        elif not self.vision.has_chooser(rgb):
            shot = self._save("coinfarm_continue_not_stable")
            raise CoinfarmError(f"等待「{desc}」稳定后提示自行消失，但尚未到选卡界面；未盲点。现场：{shot}")
        return rgb

    def _wait_chooser_ready(self, timeout: float, desc: str):
        """等选卡页稳定。只有首次自动配卡需要观察左槽，人工模式和重开只看页面。

        开始按钮只在8槽完整时才是紫色；首次进入时如果服务器/存档还是旧卡组（例如5/8），
        按钮会是禁用暗色，不能把“按钮已紫”当成选卡页就绪的必要条件。调用方随后会
        自动清空重选；真正要开局前由 _start_setup 单独等按钮可点。
        """
        rgb = self._wait_for(self.vision.has_chooser, timeout, desc, interval=0.2)
        deadline = time.monotonic() + 7.0
        required = max(1, int(self.cfg.get("chooser_stable_samples", 2)))
        min_settle = float(self.cfg.get("chooser_min_settle_seconds", 0.55))
        seen_at = time.monotonic()
        check_slots = not self._lineup_info.get("manual") and not self._deck_checked
        previous = None
        streak = 0
        last_title = -1.0
        last_filled = None
        last_button = None
        while time.monotonic() < deadline:
            self._raise_if_stop()
            # _wait_for 已检查前台并返回第一张命中帧；后续样本必须重新截屏。
            if rgb is None:
                self._assert_game_active()
                rgb = self.frame()
            last_title = self.vision.match(rgb, "chooser_title")[0]
            filled = self.vision.deck_filled_count(rgb) if check_slots else None
            last_button = self.vision.is_purple_button(rgb, (1565, 955, 1900, 1050), 0.24)
            last_filled = filled
            if last_title >= 0.98:
                streak = streak + 1 if filled == previous else 1
                previous = filled
                # 满槽且按钮紫色可立即放行；卡槽未满/按钮暗色时至少等最小入场稳定窗，
                # 然后只要标题和占用数稳定就交给自动选卡，不再等到超时。
                if streak >= required and (last_button or time.monotonic() - seen_at >= min_settle):
                    return rgb
            else:
                streak = 0
                previous = None
            rgb = None
            time.sleep(0.12)
        shot = self._save("coinfarm_chooser_not_stable")
        raise CoinfarmError(
            f"等待「{desc}」稳定超时：标题分={last_title:.3f}，已填槽={last_filled}，"
            f"开始按钮可点={last_button}，连续稳定={streak}/{required}；现场：{shot}"
        )

    # ------------------------------------------------------------ navigation

    def _find_node18(self, direction="left", tries: int = 10):
        pan = self.ui["map_pan"]
        for i in range(tries):
            rgb = self.frame()
            score, center = self.vision.map_node18(rgb)
            if score >= 0.68 and center is not None:
                self.log(f"  地图定位：第18天节点（模板分 {score:.2f}，中心 {center[0]},{center[1]}）")
                return center
            if direction == "left":
                self._swipe(pan[0], pan[1], pan[2], pan[3], pan[4])
            else:
                self._swipe(pan[2], pan[1], pan[0], pan[3], pan[4])
            time.sleep(1.45)
        return None

    def _wait_galaxy_stable(self, timeout: float, *, changed_from: int | None = None):
        """等到绿点索引/横坐标连续若干帧不再变化；滑动后不把原页误当成新页。"""
        samples = max(2, int(self.cfg.get("galaxy_stable_samples", 3)))
        interval = float(self.cfg.get("galaxy_stable_interval_seconds", 0.18))
        tolerance = float(self.cfg.get("galaxy_stable_pixel_tolerance", 2.5))
        deadline = time.monotonic() + timeout
        last_idx, last_x, streak = None, None, 0
        seen, dot = None, None
        while time.monotonic() < deadline:
            self._assert_game_active()
            rgb = self.frame()
            idx, x = self.vision.galaxy_index(rgb)
            seen, dot = idx, x
            if (idx is not None and idx == last_idx and last_x is not None
                    and x is not None and abs(float(x) - float(last_x)) <= tolerance):
                streak += 1
            elif idx is not None:
                streak = 1
            else:
                streak = 0
            last_idx, last_x = idx, x
            if (streak >= samples
                    and (changed_from is None or idx != changed_from)):
                return idx, dot
            time.sleep(interval)
        return seen, dot

    def _clear_galaxy_popups(self, rgb):
        """导航前只关闭已经通过橙色圆底+奶黄X校验的弹窗；不猜未知界面。"""
        attempts = max(0, int(self.cfg.get("galaxy_popup_dismiss_count", 3)))
        settle = float(self.cfg.get("galaxy_popup_settle_seconds", 0.9))
        for _ in range(attempts):
            controls = find_close_controls(rgb)
            if not controls:
                break
            control = controls[0]
            self.log(
                f"  🧹 星系导航前检测到已识别公告/活动弹窗，先关闭控件 @({control.x},{control.y})（评分{control.score:.2f}）",
                level="warning",
            )
            self._tap(control.x, control.y, why="金币导航前关闭已识别弹窗")
            time.sleep(settle)
            self._assert_game_active()
            rgb = self.frame()
        return rgb

    def _galaxy_page_visible(self, rgb) -> bool:
        detector = getattr(self.vision, "galaxy_page_visible", None)
        return bool(detector(rgb)) if callable(detector) else False

    def _open_galaxy_for_navigation(self):
        """确认进入真正星系页后才做索引识别，避免把公告遮挡误报成绿点识别失败。"""
        open_timeout = float(self.cfg.get("galaxy_open_timeout_seconds", 6.0))
        rgb = self.frame()
        idx, dot = self.vision.galaxy_index(rgb)
        for attempt in range(2):
            if idx is not None:
                break
            rgb = self._clear_galaxy_popups(rgb)
            rgb = self.frame()
            idx, dot = self.vision.galaxy_index(rgb)
            if idx is not None:
                break
            if self._galaxy_page_visible(rgb):
                shot = self._save("coinfarm_galaxy_index_unreadable")
                raise CoinfarmError(
                    f"星系页已打开，但读不到底部唯一绿色指示点（dot_x={dot}）；现场：{shot}"
                )
            self._tap(*self.ui["galaxy"], why="打开星系")
            deadline = time.monotonic() + open_timeout
            while time.monotonic() < deadline:
                time.sleep(0.22)
                rgb = self.frame()
                idx, dot = self.vision.galaxy_index(rgb)
                if idx is not None:
                    break
            if idx is not None:
                break
            # 点击后冒出的活动/公告弹窗也先清掉，再给第二次打开机会；未知遮挡不盲点。
            if not find_close_controls(rgb) and attempt == 1:
                break
        if idx is None:
            shot = self._save("coinfarm_galaxy_open_failed")
            rgb = self.frame()
            if self._galaxy_page_visible(rgb):
                raise CoinfarmError(
                    f"星系页已打开，但读不到底部唯一绿色指示点（dot_x={dot}）；现场：{shot}"
                )
            raise CoinfarmError(
                f"未能打开星系页面（可能被未识别的弹窗遮挡），未误报为绿点识别失败；现场：{shot}"
            )
        idx, dot = self._wait_galaxy_stable(
            float(self.cfg.get("galaxy_initial_settle_timeout_seconds", 3.0)),
        )
        if idx is None:
            shot = self._save("coinfarm_galaxy_index_unstable")
            raise CoinfarmError(f"星系底部指示点未稳定，无法确认当前世界索引（dot_x={dot}）；现场：{shot}")
        return idx, dot

    def _navigate_galaxy_to_kungfu(self):
        """从任意初始世界按真实停稳位置逐格定位功夫世界；滑动偏离时重新规划。"""
        order = self.cfg.get("galaxy_order") or []
        target = int(self.cfg.get("galaxy_target_index", 2))
        count = len(order) or 18
        target %= count
        idx, dot_x = self._open_galaxy_for_navigation()
        start = idx
        start_name = order[idx] if idx < len(order) else f"#{idx}"
        route = plan_galaxy_route(idx, target, count)
        self.log(
            f"  🌌 星系定位：初始世界「{start_name}」索引 {idx}/17（绿点x={dot_x:.1f}），"
            f"目标「功夫世界」索引 {target}；正卷{route['plus_steps']}步/倒卷{route['minus_steps']}步，"
            f"取较短的{'手指向左划' if route['direction'] == 'plus' else '手指向右划'} {route['steps']} 步"
        )
        gentle = self.ui["galaxy_swipe"]
        retry = self.ui.get("galaxy_swipe_retry") or gentle
        step_timeout = float(self.cfg.get("galaxy_step_timeout_seconds", 4.0))
        max_swipes = max(1, int(self.cfg.get("galaxy_max_swipes", 32)))
        moves = 0
        swipes = 0
        same_page_retries = 0
        while idx != target:
            if swipes >= max_swipes:
                shot = self._save("coinfarm_galaxy_route_exhausted")
                raise CoinfarmError(f"星系定位滑动{swipes}次仍未到功夫世界（当前索引{idx}）；现场：{shot}")
            route = plan_galaxy_route(idx, target, count)
            direction = route["direction"]
            swipe = retry if same_page_retries else gentle
            if direction == "plus":  # 手指向左：x 大→小，索引+1
                self._swipe(swipe[0], swipe[1], swipe[2], swipe[3], swipe[4])
            else:
                self._swipe(swipe[2], swipe[1], swipe[0], swipe[3], swipe[4])
            swipes += 1
            from_idx = idx
            actual, dot = self._wait_galaxy_stable(step_timeout, changed_from=from_idx)
            if actual == from_idx:
                if same_page_retries == 0:
                    same_page_retries = 1
                    self.log(
                        f"  ⚠ 星系慢滑后仍停在原页「{order[from_idx] if from_idx < len(order) else from_idx}」索引{from_idx}；用回退滑动参数再试一次",
                        level="warning",
                    )
                    continue
                shot = self._save("coinfarm_galaxy_step_failed")
                raise CoinfarmError(
                    f"星系慢滑两次均未离开原页索引{from_idx}（绿点x={dot}）；现场：{shot}"
                )
            if actual is None:
                shot = self._save("coinfarm_galaxy_index_unstable")
                raise CoinfarmError(f"星系滑动后绿点未稳定到有效停靠位置（dot_x={dot}）；现场：{shot}")
            same_page_retries = 0
            moves += 1
            expected = (from_idx + 1) % count if direction == "plus" else (from_idx - 1) % count
            if actual != expected:
                self.log(
                    f"  ⚠ 星系滑动实际停在「{order[actual] if actual < len(order) else actual}」索引{actual}，"
                    f"与预估{expected}不同；按真实停稳位置重新规划路线",
                    level="warning", data={"from": from_idx, "expected": expected, "actual": actual},
                )
            idx = actual
            self.log(
                f"    星系第{moves}步：{'手指向左划' if direction == 'plus' else '手指向右划'}慢滑 → "
                f"「{order[idx] if idx < len(order) else idx}」索引{idx}"
            )
        rgb = self.frame()
        locked = getattr(self.vision, "galaxy_locked", None)
        if callable(locked) and locked(rgb):
            shot = self._save("coinfarm_kungfu_world_locked")
            raise CoinfarmWorldLockedError(
                f"当前账号功夫世界未解锁，请先解锁功夫世界第18天后再开始金币工坊；现场：{shot}"
            )
        # 18格绿点横坐标是主判据（逐格标定）；中心大岛模板包含云/粒子/高亮动画，
        # 到站后刚停稳时可能只有0.35~0.87，不能因动画帧误判成“不是功夫世界”。
        settle_timeout = float(self.cfg.get("galaxy_settle_timeout_seconds", 2.5))
        settle_deadline = time.monotonic() + settle_timeout
        min_score = float(self.cfg.get("galaxy_center_min_score", 0.86))
        score, center = -1.0, None
        seen_target = idx
        confirmed = False
        while True:
            rgb = self.frame()
            seen_target, _dot = self.vision.galaxy_index(rgb)
            score, center = self.vision.galaxy_kungfu(rgb)
            if seen_target == target and center is not None and score >= min_score:
                confirmed = True
                break
            if time.monotonic() >= settle_deadline:
                break
            time.sleep(0.16)
        if seen_target != target:
            shot = self._save("coinfarm_galaxy_center_mismatch")
            raise CoinfarmError(
                f"到站等待后绿点索引不再是功夫世界（期望{target}，读到{seen_target}）；现场：{shot}"
            )
        if confirmed:
            self.log(
                f"  ✅ 星系共18个世界；从「{start_name}」共滑动{swipes}次后居中「功夫世界」"
                f"（绿点索引{target}，中心模板分 {score:.2f}）"
            )
        else:
            self.log(
                f"  ⚠ 星系绿点已稳定停在索引{target}「功夫世界」；中心岛模板分 {score:.2f} 偏低"
                f"（中心岛/云粒子仍在动画）。按唯一绿点索引判定为目标世界并继续，不因动画帧误报",
                level="warning", data={"galaxy_index": target, "galaxy_center_score": round(float(score), 4)},
            )
        self._tap(*self.ui["galaxy_kungfu"], why="选择功夫世界")
        time.sleep(1.8)
        self._tap(*self.ui["world_enter"], why="进入功夫世界")
        time.sleep(2.0)

    def ensure_level18_on_map(self, *, refresh_baseline: bool = True):
        rgb = self.frame()
        score, center = self.vision.map_node18(rgb)
        if score >= 0.72 and center is not None:
            if refresh_baseline:
                self._refresh_run_baseline()
            else:
                self._sync_balance_after_crash()
            return center
        # 不在当前视野：先从星系保证选中功夫世界，再沿地图向左拖动寻找18关。
        self.log("  [导航] 当前视野没有第18关，经星系选择功夫世界")
        self._navigate_galaxy_to_kungfu()
        for direction in ("left", "right"):
            center = self._find_node18(direction=direction, tries=9)
            if center:
                if refresh_baseline:
                    self._refresh_run_baseline()
                else:
                    self._sync_balance_after_crash()
                return center
        shot = self._save("coinfarm_node18_not_found")
        raise CoinfarmError(f"功夫世界地图上未找到第18关节点；现场：{shot}")

    def _enter_level(self, center):
        self._tap(center[0], center[1], why="选择功夫世界第18天")
        self._wait_for(self.vision.has_level_panel, 5.0, "第18天关卡面板")
        self._tap(*self.ui["start_level"], why="第18天开始战斗")
        self._tap_continue_when_settled(float(self.cfg.get("prompt_timeout_seconds", 25)), "通关提示·继续")
        return self._wait_chooser_ready(float(self.cfg.get("chooser_timeout_seconds", 20)), "选择你的植物界面")

    # ------------------------------------------------------------ round control

    def _verify_deck(self, rgb):
        scores = self.vision.deck_scores(rgb)
        count = self.vision.deck_filled_count(rgb)
        self.log(
            f"  卡组校验：已填{count}/8，"
            + "，".join(f"{k}={v:.3f}" for k, v in scores.items())
        )
        # 只在左槽精确ROI中匹配：第1格亮色原始向日葵、第2格灰色复制体、第3格白萝卜。
        # 新选变身茄子在界面里可能显示复制体费用0，进场/重开后恢复65，因此第2槽阈值兼容两种显示。
        if (count != 8 or scores["original_sunflower"] < 0.90
                or scores["imitater_sunflower"] < 0.82 or scores["white_radish"] < 0.88):
            shot = self._save("coinfarm_deck_mismatch")
            raise CoinfarmError(
                "卡组不符合要求：需要左侧前三格为「原始向日葵→灰色变身原始向日葵→白萝卜」且8槽填满。"
                f" 已填={count}，当前匹配分={scores}；现场：{shot}"
            )
        self.log("  ✅ 已确认卡组前三格：原始向日葵 / 灰色变身原始向日葵 / 白萝卜")

    # ------------------------------------------------------ seed chooser (auto lineup)

    SEED_LABELS = {"original": "原始向日葵", "imitater": "变身茄子", "radish": "白萝卜"}

    def _seed_scroll(self, direction: str, fast: bool = False):
        cfg = self.cfg["seed_selection"]
        if fast:
            points = cfg.get(f"fast_scroll_{direction}") or cfg[f"scroll_{direction}"]
            settle = float(cfg.get("fast_scroll_settle_seconds", 0.55))
        else:
            points = cfg[f"scroll_{direction}"]
            settle = float(cfg.get("scroll_settle_seconds", 0.72))
        self._swipe(*points)
        time.sleep(settle)

    @staticmethod
    def _seed_grid_diff(a, b) -> float:
        """只比较选卡网格区域；相同说明已经滚到边界或手势没有生效。"""
        left = a[600:930, 220:1120].astype(np.int16)
        right = b[600:930, 220:1120].astype(np.int16)
        return float(np.abs(left - right).mean())

    def _ensure_seed_top(self):
        """向下慢拖回到列表顶端；以拖动前后网格像素差确认已停稳，而非假设。"""
        cfg = self.cfg["seed_selection"]
        prev = self.frame()
        for _ in range(1, int(cfg.get("max_top_rewinds", 64)) + 1):
            self._seed_scroll("reverse")
            cur = self.frame()
            if self._seed_grid_diff(prev, cur) <= float(cfg.get("top_stable_diff", 1.2)):
                self._seed_scroll_pos = 0
                return cur
            prev = cur
        shot = self._save("coinfarm_seed_top_not_reached")
        raise CoinfarmError(f"选植物列表未能滚回顶端；现场：{shot}")

    def _seed_grid_position(self, hit) -> tuple[int, int]:
        """把命中的卡面中心换算成当前可见网格的（行、列，1起）。"""
        cfg = self.cfg["seed_selection"]
        x, y = hit["center"]
        columns = cfg.get("grid_columns_x") or [292, 482, 662, 831, 1017]
        col = min(range(len(columns)), key=lambda i: abs(x - columns[i])) + 1
        pitch = float(cfg.get("grid_row_pitch", 156))
        row = max(1, int((y - float(cfg.get("grid_row_anchor_y", 580))) // pitch) + 1)
        return row, col

    def _seed_match(self, rgb, name: str):
        cfg = self.cfg["seed_selection"]
        score, center, box = self.vision.find_seed_card(rgb, name)
        fully_visible = (
            box["top"] >= int(cfg.get("visible_top", 590))
            and box["top"] + box["height"] <= int(cfg.get("visible_bottom", 940))
        )
        if score >= float(cfg["match"][name]) and fully_visible:
            return {"score": float(score), "center": tuple(center), "box": dict(box)}
        return None

    def _seed_observe(self, rgb, names, position: int, sightings: dict, *, fast: bool = False):
        """一帧内同时识别多个目标；顺路看到的卡只记录，不改变选择顺序。"""
        hits = {}
        for name in names:
            hit = self._seed_match(rgb, name)
            if hit is None:
                continue
            local_row, col = self._seed_grid_position(hit)
            rec = {
                **hit, "view_row": local_row, "view_col": col,
                "scroll_pos": int(position), "global_row": int(position) + local_row,
                "fast": bool(fast),
            }
            hits[name] = rec
            if sightings is not None:
                bucket = sightings.setdefault(name, [])
                if not any(s["scroll_pos"] == rec["scroll_pos"] for s in bucket):
                    bucket.append(rec)
                if name == "radish":
                    logged = getattr(self, "_seed_logged_cells", None)
                    if logged is None:
                        logged = set()
                        self._seed_logged_cells = logged
                    cell = (rec["global_row"], col)
                    if cell not in logged:
                        logged.add(cell)
                        estimate = "（快扫估算）" if fast else ""
                        self.log(
                            f"  📍 顺路定位白萝卜：约第{rec['global_row']}行第{col}列{estimate}"
                            f"（当前屏第{local_row}行，扫描位置{position}，模板分{rec['score']:.3f}）",
                            level="success",
                        )
        return hits

    def _seed_scroll_step(self, rgb, direction: str, *, fast: bool = False):
        """滚一步并确认网格是否真的移动；没有移动时不改写位置计数。"""
        cfg = self.cfg["seed_selection"]
        self._seed_scroll(direction, fast=fast)
        cur = self.frame()
        diff = self._seed_grid_diff(rgb, cur)
        moved = diff > float(cfg.get("bottom_stable_diff", cfg.get("top_stable_diff", 1.2)))
        if moved:
            step = 1 if direction == "forward" else -1
            self._seed_scroll_pos = max(0, int(getattr(self, "_seed_scroll_pos", 0)) + step)
        return cur, moved, diff

    def _seed_best_sighting(self, name: str, sightings: dict, current: int):
        # 快扫可能一次越过不止一行，其“位置”只是手势次数，不能当作精确定位坐标。
        candidates = [s for s in (sightings.get(name) or []) if not s.get("fast")]
        if not candidates:
            return None
        return min(candidates, key=lambda s: (abs(int(s["scroll_pos"]) - int(current)), -float(s["score"])))

    def _seed_sweep_forward(self, rgb, target: str, names, progress: float,
                            sightings: dict, *, fast: bool = False):
        """从当前位置向下扫到视觉底部；每帧同时识别 names，命中即停，不猜行数。"""
        cfg = self.cfg["seed_selection"]
        label = self.SEED_LABELS[target]
        limit = int(cfg.get("max_fast_scan_steps" if fast else "max_sweep_steps", 120))
        confirmations = max(1, int(cfg.get("bottom_confirmations", 2)))
        unchanged = 0
        for step in range(limit + 1):
            hits = self._seed_observe(rgb, names, int(getattr(self, "_seed_scroll_pos", 0)), sightings, fast=fast)
            hit = hits.get(target)
            if hit is not None:
                mode = "受限快扫" if fast else "向下慢扫"
                self.log(
                    f"  🔎 {label}识别成功：{mode}到位置{hit['scroll_pos']}时命中，模板分{hit['score']:.3f}，"
                    f"约第{hit['global_row']}行第{hit['view_col']}列，图标中心{hit['center']}",
                    level="success",
                )
                self._save(f"coinfarm_seed_{target}_visible")
                return rgb, hit, "found"
            if step == limit:
                return rgb, None, "limit"
            self.on_progress(progress, f"选卡：向下列表寻找{label}（位置{getattr(self, '_seed_scroll_pos', 0)}）")
            rgb, moved, _ = self._seed_scroll_step(rgb, "forward", fast=fast)
            if moved:
                unchanged = 0
                continue
            # 少数极短快扫可能没有被游戏接收：第一次无位移时用普通速度确认一次，避免把“没滑动”误判为到底。
            if fast and unchanged == 0:
                rgb, moved, _ = self._seed_scroll_step(rgb, "forward", fast=False)
                if moved:
                    unchanged = 0
                    continue
            unchanged += 1
            if unchanged >= confirmations:
                return rgb, None, "bottom"
        return rgb, None, "limit"

    def _seed_seek_recorded(self, rgb, name: str, sightings: dict, progress: float):
        """按顺路记录的位置逐帧回找；这是有界定位，不是从顶端重新盲扫。"""
        cfg = self.cfg["seed_selection"]
        label = self.SEED_LABELS[name]
        position = int(getattr(self, "_seed_scroll_pos", 0))
        candidates = sorted(
            [s for s in (sightings.get(name) or []) if not s.get("fast")],
            key=lambda s: (abs(int(s["scroll_pos"]) - position), -float(s["score"])),
        )
        for candidate in candidates:
            target_pos = int(candidate["scroll_pos"])
            while True:
                hit = self._seed_observe(rgb, (name,), position, sightings).get(name)
                if hit is not None:
                    return rgb, hit
                if position == target_pos:
                    break
                direction = "forward" if target_pos > position else "reverse"
                self.on_progress(
                    progress,
                    f"选卡：按记录定位{label}（第{candidate['global_row']}行第{candidate['view_col']}列，"
                    f"位置{position}→{target_pos}）",
                )
                rgb, moved, _ = self._seed_scroll_step(rgb, direction)
                position = int(getattr(self, "_seed_scroll_pos", 0))
                if not moved:
                    break
        return rgb, None

    def _seed_full_fast_scan(self, rgb, name: str, progress: float, sightings: dict):
        """记录的坐标没追上时：回顶端，再用小幅度快滚把整个列表从头扫到底。"""
        label = self.SEED_LABELS[name]
        self.on_progress(progress, f"自动配卡：回到顶端，准备受限快滚全表寻找{label}")
        rgb = self._ensure_seed_top()
        self._seed_scroll_pos = 0
        self.log(
            f"  🔁 已回到选卡列表顶端：开始受限快滚全表寻找{label}（每次固定小幅度，逐帧核对，到视觉底部才停）",
            level="warning",
        )
        return self._seed_sweep_forward(rgb, name, (name,), progress, sightings, fast=True)

    def _seed_missing_message(self, name: str, reason: str, threshold: float) -> str:
        where = "已滚动到选卡列表底部" if reason == "bottom" else "达到安全扫描上限且仍未确认到底"
        return f"{where}仍未识别到{self.SEED_LABELS[name]}（模板阈值{threshold:.2f}）"

    def _cleanup_seed_not_found(self, reason: str):
        """选卡阶段无法继续时，用既有暂停→退出→确认路径回到功夫世界地图。"""
        self.log(f"  ⚠ {reason}；现在通过暂停菜单安全返回主世界地图", level="warning")
        previous = self._stop_checks_suspended
        self._stop_checks_suspended = True
        try:
            info = self._exit_to_map()
        finally:
            self._stop_checks_suspended = previous
        self.log("  🗺 已确认返回主世界地图并结束本次金币任务；已完成轮次和收益保留", level="warning")
        return info

    def _click_seed_and_confirm(self, name: str, rgb, center, score, step: int, expected_count: int):
        label = self.SEED_LABELS[name]
        self._tap(center[0], center[1], why=f"自动选择{label}")
        deadline = time.monotonic() + 3.0
        last_count = 0
        scores = {}
        # 2026-12-17实机：白萝卜已正确选中、最终稳定截图匹配0.960，但卡槽数先变成3，
        # 卡面尚在入场动画时同一次读取的新槽模板出现瞬时负分，旧逻辑立即误报并终止。
        # 必须同时满足“数量够 + 目标槽模板达标”并连续稳定采样，不能用过渡帧判错。
        target_key = {"original": "original_sunflower", "imitater": "imitater_sunflower",
                      "radish": "white_radish"}[name]
        min_score = {"original": 0.90, "imitater": 0.82, "radish": 0.88}[name]
        stable_samples = 0
        total_good_samples = 0
        while time.monotonic() < deadline:
            time.sleep(0.25)
            rgb = self.frame()
            last_count = self.vision.deck_filled_count(rgb)
            scores = self.vision.deck_scores(rgb)
            if last_count >= expected_count and scores[target_key] >= min_score:
                stable_samples += 1
                total_good_samples += 1
            else:
                stable_samples = 0
            if stable_samples >= 2:
                break
        self.log(
            f"  ➕ 点击{label}后：左槽已填{last_count}/8，"
            f"复核分 original={scores['original_sunflower']:.3f}, "
            f"imitater={scores['imitater_sunflower']:.3f}, radish={scores['white_radish']:.3f}"
            f"，目标槽稳定采样={stable_samples}/2，累计达标帧={total_good_samples}"
        )
        if last_count < expected_count:
            shot = self._save(f"coinfarm_seed_{name}_click_failed")
            raise CoinfarmError(f"点击{label}后左槽没有增加到{expected_count}张；现场：{shot}")
        # 每张卡立即用对应左槽复核，避免滚动点击落到相似卡上却自以为成功。
        if name == "original" and scores["original_sunflower"] < 0.90:
            shot = self._save("coinfarm_seed_original_mismatch")
            raise CoinfarmError(f"点击后第1槽不是亮色原始向日葵（分{scores['original_sunflower']:.3f}）；现场：{shot}")
        if name == "imitater" and scores["imitater_sunflower"] < 0.82:
            shot = self._save("coinfarm_seed_imitater_mismatch")
            raise CoinfarmError(f"点击后第2槽不是灰色原始向日葵复制体（分{scores['imitater_sunflower']:.3f}）；现场：{shot}")
        if name == "radish" and scores["white_radish"] < 0.88:
            shot = self._save("coinfarm_seed_radish_mismatch")
            raise CoinfarmError(f"点击后第3槽不是白萝卜（分{scores['white_radish']:.3f}）；现场：{shot}")
        # 选卡后的详情面板/入场动画可能让中间偶发一帧读数不达标；只要确认窗口结束时
        # 真实画面已是“数量够 + 目标槽模板达原阈值”，就不能因为连续计数被清零而误报。
        # 真错卡在最终状态仍低于阈值，会走上面的 mismatch 分支被拒绝。
        if stable_samples < 2:
            if total_good_samples < 1:
                shot = self._save(f"coinfarm_seed_{name}_not_stable")
                raise CoinfarmError(f"点击{label}后目标卡面未达标（累计达标帧{total_good_samples}）；现场：{shot}")
            self.log(
                f"  ℹ 点击{label}后偶发过渡帧打断了连续计数，但确认窗口末尾的最终卡槽已达标"
                f"（数量{last_count}/{expected_count}，{target_key}={scores[target_key]:.3f}≥{min_score:.2f}），"
                "以最终实屏状态判定选中成功，不误报",
                level="warning", data={"seed": name, "stable_samples": stable_samples,
                                      "total_good_samples": total_good_samples,
                                      "target_score": round(float(scores[target_key]), 4)},
            )
        self.log(f"  ✅ 已自动选中：{label}（列表滚动态第{step}格）", level="success")
        return rgb

    def _ensure_seed_lineup(self, rgb):
        """清空→回顶→依次找原始向日葵、变身茄子、白萝卜→任意补满8槽→逐槽复核。"""
        t0 = time.monotonic()
        cfg = self.cfg["seed_selection"]
        scores = self.vision.deck_scores(rgb)
        count = self.vision.deck_filled_count(rgb)
        already_ok = (
            count == 8 and scores["original_sunflower"] >= 0.90
            and scores["imitater_sunflower"] >= 0.82 and scores["white_radish"] >= 0.88
        )
        if already_ok:
            reader = getattr(self.vision, "read_deck_sunflower_cost", None)
            deck_cost = reader(rgb) if callable(reader) else None
            if deck_cost is not None:
                self._detected_sun_cost = deck_cost
                self.log(f"  💰 已从左侧向日葵卡面读取阳光费用：{deck_cost}（用于种植株数核对）")
            self.log("  ♻ 卡组已是上次保存的完整目标阵容，跳过重选直接复用")
            return rgb, {"prepared": False, "reused_saved": True, "filled_count": count,
                         "plant_sun_cost": self._detected_sun_cost,
                         "deck_scores": {k: round(v, 4) for k, v in scores.items()}}
        self.log(
            f"  🧹 卡组未就绪（已填{count}/8），开始全自动选卡："
            "清空→回顶→原始向日葵→变身茄子→白萝卜→补满余下5槽"
        )
        self.on_progress(8.0, "自动配卡：清空当前卡组")
        self._tap(*cfg["clear_button"], why="清空卡牌（自动配卡起点）")
        deadline = time.monotonic() + 2.5
        while True:
            time.sleep(0.3)
            rgb = self.frame()
            cleared = self.vision.deck_filled_count(rgb)
            if cleared == 0:
                break
            if time.monotonic() >= deadline:
                shot = self._save("coinfarm_seed_clear_failed")
                raise CoinfarmError(f"点击清空后左槽仍显示{cleared}张；现场：{shot}")
        evidence_cleared = self._save("coinfarm_lineup_cleared")
        self.log(f"  🧹 已清空旧卡牌并确认左侧8槽为空；留证 {evidence_cleared}")
        self.on_progress(8.05, "自动配卡：滚动列表回顶端")
        sightings = {}
        self._seed_logged_cells = set()
        cfg = self.cfg["seed_selection"]
        try:
            rgb = self._ensure_seed_top()
            self._seed_scroll_pos = 0
            # 必须按用户验证过的顺序选：先原向日葵，变身茄子才会变成正确的灰色复制体。
            # 但“看”可以并行：从顶端向下找原始向日葵时，每帧同时识别三个目标并记录位置。
            self.on_progress(8.1, "自动配卡：向下寻找原始向日葵（同时记录变身茄子和白萝卜位置）")
            rgb, orig_hit, orig_reason = self._seed_sweep_forward(
                rgb, "original", ("original", "imitater", "radish"), 8.1, sightings,
            )
            if orig_hit is None:
                self._save("coinfarm_seed_original_not_found")
                raise SeedNotFoundError(self._seed_missing_message(
                    "original", orig_reason, float(cfg["match"]["original"]),
                ))
            orig_step = int(orig_hit["scroll_pos"])
            reader = getattr(self.vision, "read_seed_cost", None)
            detected_cost = reader(rgb, orig_hit["box"]) if callable(reader) else None
            if detected_cost is not None:
                self._detected_sun_cost = detected_cost
                self.log(f"  💰 已从选卡中的原始向日葵卡面读取阳光费用：{detected_cost}")
            rgb = self._click_seed_and_confirm(
                "original", rgb, orig_hit["center"], orig_hit["score"], orig_step, 1,
            )
            evidence_orig = self._save("coinfarm_lineup_original_selected")

            self.on_progress(8.3, "自动配卡：寻找并选择变身茄子")
            imit_hit = self._seed_observe(
                rgb, ("imitater", "radish"), self._seed_scroll_pos, sightings,
            ).get("imitater")
            if imit_hit is None:
                best = self._seed_best_sighting("imitater", sightings, self._seed_scroll_pos)
                if best is not None:
                    self.log(
                        f"  🧭 途中已定位变身茄子：约第{best['global_row']}行第{best['view_col']}列；"
                        f"当前滚动位置{self._seed_scroll_pos}，按记录位置前往",
                    )
                    rgb, imit_hit = self._seed_seek_recorded(rgb, "imitater", sightings, 8.3)
            if imit_hit is not None:
                imit_reason = "found"
            elif sightings.get("imitater"):
                rgb, imit_hit, imit_reason = self._seed_full_fast_scan(rgb, "imitater", 8.3, sightings)
            else:
                # 第一遍只扫到原始向日葵；若此前没有看到变身茄子，它只可能在当前位置下方，继续向下而非默认反向。
                rgb, imit_hit, imit_reason = self._seed_sweep_forward(
                    rgb, "imitater", ("imitater", "radish"), 8.3, sightings,
                )
                if imit_hit is None and imit_reason == "bottom":
                    # 极少数选框动画造成首遍漏检：回顶快扫兜底，仍找不到才报错。
                    rgb, imit_hit, imit_reason = self._seed_full_fast_scan(rgb, "imitater", 8.3, sightings)
            if imit_hit is None:
                self._save("coinfarm_seed_imitater_not_found")
                raise SeedNotFoundError(self._seed_missing_message(
                    "imitater", imit_reason, float(cfg["match"]["imitater"]),
                ))
            imit_step = int(imit_hit["scroll_pos"])
            rgb = self._click_seed_and_confirm(
                "imitater", rgb, imit_hit["center"], imit_hit["score"], imit_step, 2,
            )
            evidence_imit = self._save("coinfarm_lineup_imitater_selected")
            self.log("  ✅ 变身茄子已复制为灰色原始向日葵（界面暂显示费用0，进场/重开后为65）")

            self.on_progress(8.55, "自动配卡：按记录定位并选择白萝卜")
            radish_hit = self._seed_observe(
                rgb, ("radish",), self._seed_scroll_pos, sightings,
            ).get("radish")
            if radish_hit is None:
                best = self._seed_best_sighting("radish", sightings, self._seed_scroll_pos)
                if best is not None:
                    self.log(
                        f"  🧭 已提前看到白萝卜：约第{best['global_row']}行第{best['view_col']}列；"
                        f"当前滚动位置{self._seed_scroll_pos}，按记录位置快速前往",
                        level="success",
                    )
                    rgb, radish_hit = self._seed_seek_recorded(rgb, "radish", sightings, 8.55)
            if radish_hit is None:
                # 记录的位置没有追上，或前两段过程中从未看到白萝卜：回到顶端，受限快滚全表重找。
                rgb, radish_hit, radish_reason = self._seed_full_fast_scan(rgb, "radish", 8.55, sightings)
            else:
                radish_reason = "found"
            if radish_hit is None:
                self._save("coinfarm_seed_radish_not_found")
                raise SeedNotFoundError(self._seed_missing_message(
                    "radish", radish_reason, float(cfg["match"]["radish"]),
                ))
            radish_step = int(radish_hit["scroll_pos"])
            rgb = self._click_seed_and_confirm(
                "radish", rgb, radish_hit["center"], radish_hit["score"], radish_step, 3,
            )
            evidence_radish = self._save("coinfarm_lineup_radish_selected")
        except SeedNotFoundError as exc:
            try:
                self._cleanup_seed_not_found(str(exc))
            except Exception as cleanup_exc:
                raise CoinfarmError(f"{exc}；自动返回主世界地图也失败：{cleanup_exc}") from cleanup_exc
            raise SeedNotFoundError(f"{exc}；已自动返回功夫世界主地图") from exc
        self.on_progress(8.8, "自动配卡：任意补满余下5个卡槽")
        for i, (x, y) in enumerate(cfg["fill_points"], 1):
            before = self.vision.deck_filled_count(rgb)
            if before >= 8:
                break
            self._tap(x, y, why=f"自动选择补位植物{i}")
            deadline = time.monotonic() + 2.2
            while True:
                time.sleep(0.3)
                rgb = self.frame()
                now_count = self.vision.deck_filled_count(rgb)
                if now_count > before or time.monotonic() >= deadline:
                    break
            if now_count <= before:
                shot = self._save("coinfarm_seed_filler_failed")
                raise CoinfarmError(f"补位植物{i}没有进入卡槽（仍{before}张）；现场：{shot}")
            self.log(f"  ➕ 补位植物{i}已选中：左槽 {before}→{now_count}/8")
        rgb = self.frame()
        evidence_full = self._save("coinfarm_lineup_ready_full")
        self._verify_deck(rgb)
        info = {
            "prepared": True, "reused_saved": False,
            "seconds": round(time.monotonic() - t0, 2),
            "plant_sun_cost": self._detected_sun_cost,
            "scroll_positions": {"original": orig_step, "imitater": imit_step, "radish": radish_step},
            "scroll_steps": {"original_forward": orig_step, "imitater_reverse": imit_step, "radish_forward": radish_step},
            "sightings": {
                name: [
                    {"scroll_pos": s["scroll_pos"], "row": s["global_row"], "col": s["view_col"],
                     "score": round(s["score"], 3), "fast": s["fast"]}
                    for s in sightings.get(name, [])
                ]
                for name in ("original", "imitater", "radish")
            },
            "evidence": {"cleared": evidence_cleared, "original": evidence_orig, "imitater": evidence_imit,
                         "radish": evidence_radish, "full": evidence_full},
        }
        self.log(
            f"  💾 新卡组已保存：8/8槽，原始向日葵→灰色变身原始向日葵→白萝卜，"
            f"自动选卡耗时{info['seconds']}秒；下一步立即开局，重开会复用此卡组",
            level="success", data=info,
        )
        return rgb, info

    def _wait_manual_start(self):
        """由玩家在游戏内确认，等待期间不点击、不识别卡牌，也不消耗单轮预算。"""
        self.on_progress(8, "等待人工选卡：请在模拟器点右下角「开始战斗」")
        self.log(
            "  请在模拟器选满8格，前三格依次为原始向日葵、变身茄子复制原始向日葵、白萝卜。"
            "点右下角【开始战斗】确认，进入准备场后交给脚本操作。"
        )
        while True:
            self._raise_if_stop()
            self._assert_game_active()
            rgb = self.frame()
            if self.vision.is_ready_banner(rgb, 0.95)[0]:
                reader = getattr(self.vision, "read_deck_sunflower_cost", None)
                deck_cost = reader(rgb) if callable(reader) else None
                if deck_cost is not None:
                    self._detected_sun_cost = deck_cost
                    self.log(f"  💰 已从左侧原始向日葵卡面读取阳光费用：{deck_cost}")
                self._lineup_info["confirmed"] = True
                self.log("  ✅ 已确认人工选卡并进入准备场，本次任务后续自动复用，不再检查卡组", level="success")
                self._checkpoint()
                return self.vision.read_sun(rgb).value
            time.sleep(0.35)

    def _start_setup(self):
        # 多轮重开后，标题/卡槽可能先出现而底部按钮仍在入场过渡；等紫色按钮真正可点再发操作。
        button_deadline = time.monotonic() + 3.0
        ready_button = False
        while time.monotonic() < button_deadline:
            self._raise_if_stop()
            self._assert_game_active()
            probe = self.frame()
            if self.vision.is_purple_button(probe, (1565, 955, 1900, 1050), 0.24):
                ready_button = True
                break
            time.sleep(0.12)
        if not ready_button:
            raise CoinfarmError("选植物界面的开始战斗按钮尚未进入可点击状态，未盲点；请检查过渡动画或卡组")
        self._tap(*self.ui["start_setup"], why="选植物界面右下角开始战斗")
        setup_timeout = float(self.cfg.get("setup_timeout_seconds", 18))
        left = self._round_left()
        if left != float("inf"):
            setup_timeout = min(setup_timeout, max(0.8, left - 8.0))
        rgb = self._wait_for(
            lambda f: self.vision.is_ready_banner(f, 0.95)[0],
            setup_timeout, "可种植提示条",
            interval=0.24,
        )
        sun_before = self.vision.read_sun(rgb).value
        self._wait_setup_unlock()
        return sun_before

    def _wait_setup_unlock(self):
        self.log("  ✅ 已出现「将植物全部种到场上…」可种植提示，等待操作解锁")
        # 实测提示条在约6.4s首次出现，但立刻连点会被吞；约8s才真正接收输入。
        settle = float(self.cfg.get("ready_settle_seconds", 2.0))
        left = self._round_left()
        if left != float("inf"):
            settle = min(settle, max(0.0, left - 6.0))
        time.sleep(settle)
        self._raise_if_stop()
        self._assert_game_active()

    def _round_left(self) -> float:
        return float("inf") if self.round_deadline is None else self.round_deadline - time.monotonic()

    def _round_budget_error(self, stage: str, reserve: float = 0.0) -> CoinfarmError:
        limit = float(self.cfg.get("round_timeout_seconds", 60.0))
        return CoinfarmError(
            f"第 {self.round_no} 轮超过 {limit:g}s 时间预算（阶段：{stage}，保留{reserve:g}s）；"
            "已停止本轮扩展重试，现场保留用于安全检查"
        )

    def _plant_verified_and_trigger(self, round_no: int | None = None) -> dict:
        """逐株闭环种植：选卡→落点→阳光实际扣65→下一株；确认达标后立即触发强化。

        旧版在0.8秒内盲发21个tap，只根据shell成功误报10株；实机多轮截图常仅2~3株落地。
        这里每次落点都有独立扣费证据，任何未确认的格子单独重试，不重播前面已成功的格子。
        """
        cfg = self.cfg
        rn = self.round_no if round_no is None else round_no
        cost = int(cfg.get("plant_sun_cost", 65))
        cells = [tuple(c) for c in cfg["cells"]]
        target_plants = int(cfg.get("plant_target", len(cells)))
        cells = cells[:target_plants]
        minimum = int(cfg.get("plant_min_verified", 8))
        max_attempts = int(cfg.get("plant_max_attempts_per_cell", 5))
        confirm_timeout = float(cfg.get("plant_confirm_timeout_seconds", 3.0))
        select_timeout = float(cfg.get("plant_card_select_timeout_seconds", 1.2))
        card_settle = float(cfg.get("plant_card_settle_seconds", 0.08))
        poll = float(cfg.get("plant_poll_seconds", 0.06))
        phase_limit = float(cfg.get("plant_phase_max_seconds", 26.0))
        card_x, card_y = cfg["cards"]["imitater"]
        started = time.monotonic()
        phase_cutoff = started + phase_limit
        rgb = self.frame()
        initial_reading = self.vision.read_sun(rgb)
        if initial_reading.value is None:
            shot = self._save(f"coinfarm_round{rn:02d}_sun_unreadable")
            raise CoinfarmError(f"准备阶段读不到左上角阳光余额（{initial_reading.text!r}），无法逐株确认；现场：{shot}")
        expected = int(initial_reading.value)
        initial_sun = expected
        records = []
        stop_early = False
        catalyst_start_sent_at = None
        self.log(
            f"  🌱 逐株闭环开始：初始阳光 {initial_sun}，目标最左两列{cells and len(cells)}格各1株；"
            f"每株需实扣{cost}阳光，至少确认{minimum}株才开战"
        )
        for idx, (x, y) in enumerate(cells):
            if stop_early:
                break
            target = expected - cost
            rec = {"slot": idx, "x": x, "y": y, "sun_before": expected, "target": target,
                   "verified": False, "attempts": [], "taps": [], "observed": []}
            for attempt in range(1, max_attempts + 1):
                if time.monotonic() >= phase_cutoff:
                    if sum(r["verified"] for r in records) >= minimum:
                        stop_early = True
                        self.log(
                            f"  ⚠ 逐株验证阶段达到自设{phase_limit:g}s预算；已确认达标，停止继续尝试剩余格并立即开战",
                            level="warning",
                        )
                    break
                if self._round_left() <= 3.0:
                    raise self._round_budget_error("逐株种植", reserve=3.0)
                rgb = self.frame()
                reading = self.vision.read_sun(rgb)
                if reading.value == target:
                    # 上一尝试其实已成功，只是手机阳光数字滚动/截图稍慢；不重复扣费也不再点。
                    rec["verified"] = True
                    rec["verified_by"] = "delayed_sun_settlement"
                    break
                if reading.value is not None and target < reading.value < expected:
                    # 阳光正在滚动扣费中，只观察，不在动画中追加落点。
                    rec["observed"].append({"at": round(time.monotonic() - started, 2), "sun": reading.value,
                                            "phase": "rolling"})
                    time.sleep(poll)
                    continue
                selected, metric = self.vision.imitater_selected(rgb)
                if not selected:
                    self._tap(card_x, card_y, why=f"第{idx + 1}株选择灰色变身原始向日葵")
                    rec["taps"].append({"what": "card", "x": card_x, "y": card_y})
                    select_deadline = min(time.monotonic() + select_timeout, phase_cutoff)
                    while time.monotonic() < select_deadline:
                        time.sleep(poll)
                        rgb = self.frame()
                        selected, metric = self.vision.imitater_selected(rgb)
                        if selected:
                            break
                    if not selected:
                        rec["attempts"].append({"attempt": attempt, "result": "card_not_selected", "metric": round(metric, 2)})
                        self.log(f"  ⚠ 格{idx} 第{attempt}次：灰色变身卡未进入选中态（色差{metric:.1f}），不点格子，重试", level="warning")
                        continue
                    time.sleep(card_settle)
                rec["taps"].append({"what": "cell", "x": x, "y": y})
                tapped_at = time.monotonic()
                rec["tapped_at"] = round(tapped_at - started, 3)
                if idx == len(cells) - 1:
                    # 前9株已逐株确认变橙。第10株+开战放在同一个Android shell里精确定时：
                    # 去掉两次独立ADB子进程调度抖动，在“落点已被接受、仍在变身”的窗口立即开战。
                    rec["role"] = "transform_catalyst"
                    delay = float(cfg.get("trigger_catalyst_delay_seconds", 0.06))
                    rec["trigger_delay_seconds"] = delay
                    sx, sy = self.ui["start_wave"]
                    cmd = f"input tap {int(x)} {int(y)}; sleep {delay}; input tap {int(sx)} {int(sy)}"
                    shell_started = time.monotonic()
                    res = self._shell(cmd, timeout=12)
                    rec["catalyst_shell_returncode"] = res.returncode
                    rec["catalyst_shell_seconds"] = round(time.monotonic() - shell_started, 3)
                    if res.returncode != 0:
                        raise CoinfarmError(f"第10株催化脚本失败：{res.stderr[:200]!r}")
                    catalyst_start_sent_at = tapped_at + delay
                    break
                self._tap(x, y, why=f"第{idx + 1}株落点({x},{y})")
                tapped_at = time.monotonic()
                rec["tapped_at"] = round(tapped_at - started, 3)
                confirm_deadline = min(tapped_at + confirm_timeout, self.round_deadline or (tapped_at + confirm_timeout + 30))
                if self.round_deadline is not None:
                    confirm_deadline = min(confirm_deadline, self.round_deadline - 2.0)
                observed = []
                while time.monotonic() < confirm_deadline:
                    time.sleep(poll)
                    rgb = self.frame()
                    reading = self.vision.read_sun(rgb)
                    value = reading.value
                    if value is not None:
                        observed.append(value)
                    if value == target:
                        rec["verified"] = True
                        rec["verified_by"] = "sun_decreased_exactly_cost"
                        break
                rec["observed"].append({"at": round(time.monotonic() - started, 2), "sun": observed, "phase": "confirm"})
                rec["attempts"].append({"attempt": attempt, "result": "verified" if rec["verified"] else "no_confirmed_deduction",
                                        "metric_after": round(metric, 2)})
                if rec["verified"]:
                    self.log(
                        f"    🌻 格{idx + 1}/{len(cells)} 落点({x},{y}) 已确认：阳光 {expected}→{target}（−{cost}），第{attempt}次成功",
                        level="success", data={"slot": idx, "attempt": attempt, "sun_before": expected, "sun_after": target},
                    )
                    break
                self.log(
                    f"  ⚠ 格{idx} 第{attempt}次落点未观察到阳光扣费滚动到{target}，保留已成功植物，仅重试该格",
                    level="warning",
                )
            records.append(rec)
            if rec["verified"]:
                expected = target
        verified = [r for r in records if r["verified"]]
        verified_count = len(verified)
        catalyst = next((r for r in records if r.get("role") == "transform_catalyst"), None)
        occ = self.vision.plant_occupancy(rgb, cells=cells, threshold=int(cfg.get("plant_visual_min_pixels", 1600)))
        if verified_count < minimum:
            shot = self._save(f"coinfarm_round{rn:02d}_plants_not_qualified")
            raise CoinfarmError(
                f"逐株种植未达标：仅{verified_count}/{len(cells)}株确认扣费，至少需{minimum}株；"
                f"阳光{initial_sun}→{expected}，视觉占地{occ['occupied_count']}格；未开战。现场：{shot}"
            )
        # 实机关键时序：最后一次落点扣费确认后必须立刻开战，才能进入金色增产窗口。
        # 此刻最后一株仍可能是灰色土豆形态，开战后会完成变身；等“全橙”再点会变成普通战斗。
        pre_orange_count = occ["occupied_count"]
        elapsed_to_trigger = time.monotonic() - started
        trigger_at = None
        trigger_attempts = []
        max_trigger_attempts = int(cfg.get("trigger_max_attempts", 4))
        for attempt in range(1, max_trigger_attempts + 1):
            if attempt == 1 and catalyst_start_sent_at is not None:
                # 第10株与开战已在同一Android shell内定时发出，这里只复核结果，不再补发第一击。
                clicked_at = catalyst_start_sent_at
            else:
                clicked_at = time.monotonic()
                self._tap(*self.ui["start_wave"], why=f"已确认{verified_count}株落点扣费，立即开始战斗进入增产窗口")
            check_rgb = self.frame()
            button_still_there = self.vision.has_start_wave_button(check_rgb)
            trigger_attempts.append({"attempt": attempt, "at": round(clicked_at - started, 3),
                                     "button_still_present": button_still_there})
            if not button_still_there:
                trigger_at = clicked_at
                break
            if attempt < max_trigger_attempts:
                self.log(f"  ⚠ 第{attempt}次点【开始战斗】后紫色按钮仍在，判定本次点击未被接受；保留最后一株变身窗口，立即补点", level="warning")
                time.sleep(float(cfg.get("trigger_retry_gap_seconds", 0.05)))
        if trigger_at is None:
            shot = self._save(f"coinfarm_round{rn:02d}_start_wave_not_accepted")
            raise CoinfarmError(
                f"已确认{verified_count}株落点，但连续{max_trigger_attempts}次点【开始战斗】后准备按钮仍可见，未确认进入强化战斗；现场：{shot}"
            )
        if len(trigger_attempts) > 1:
            self.log(
                f"  ✅ 开战点击握手：前{len(trigger_attempts) - 1}次未被接受后，第{len(trigger_attempts)}次点下立即进入战斗（紫色按钮消失）",
                level="success", data={"trigger_attempts": trigger_attempts},
            )
        # 留证用已确认成功的同帧先保存；不为了截图延后开始战斗。
        evidence = ""
        try:
            name = datetime.now().strftime("%Y%m%d_%H%M%S") + f"_coinfarm_round{rn:02d}_plants_verified.png"
            path = os.path.join(ROOT, "logs", "shots", name)
            Image.fromarray(rgb).save(path)
            evidence = path
        except Exception:
            pass
        status_text = (f"{verified_count}株已完整确认并橙色就绪；第{verified_count + 1}株已选卡落点，作为变身催化剂"
                       if catalyst else f"全部{verified_count}株已就绪")
        self.log(
            f"  ✅ 逐株种植：{status_text}；已确认株各自扣{cost}阳光（{initial_sun}→{expected}），"
            f"触发前橙色花瓣实检{pre_orange_count}/{len(cells)}格；第{len(cells)}株落点后"
            f"{float(cfg.get('trigger_catalyst_delay_seconds', 0.06)):g}s立即点右上角【开始战斗】，不等待全橙。"
            f"逐株段总耗时{elapsed_to_trigger:.2f}s；证据：{evidence}",
            level="success",
            data={"plants": verified_count, "target": len(cells), "minimum": minimum,
                  "sun_before": initial_sun, "sun_after": expected, "visual_occupied_pre_trigger": pre_orange_count,
                  "seconds": round(elapsed_to_trigger, 3),
                  "evidence": evidence},
        )
        return {
            "gesture_seconds": round(elapsed_to_trigger, 3), "plants": verified_count,
            "verified_plants": verified_count, "transformed_plants_pre_trigger": pre_orange_count,
            "target_plants": len(cells), "minimum_required": minimum,
            "catalyst_plant_tapped": catalyst is not None,
            "catalyst_delay_seconds": catalyst.get("trigger_delay_seconds") if catalyst else None,
            "sun_before": initial_sun, "sun_after": expected, "sun_cost_each": cost,
            "visual": occ, "evidence": evidence, "strategy": "per_cell_verified",
            "records": records, "trigger_at": trigger_at, "trigger_attempts": trigger_attempts,
        }

    def _burst_and_trigger(self, round_no: int | None = None) -> dict:
        """三列同步速种：一条ADB shell连续发30次卡→格点击，末尾立即开战。

        实机机制：变身茄子的金色增产窗口要求15株在短时间内连续种下，让变身周期重叠。
        逐株等截图/阳光OCR会让前几株早已结束变身，虽然扣费能逐株证明，但开战时已没有金币增产。
        因此批次中不插入截图/OCR/逐株等待，复用开战确认帧核对总扣费。
        """
        cfg = self.cfg
        cells = [tuple(c) for c in cfg["cells"]]
        expected = int(cfg.get("burst_expected_plants", 15))
        if len(cells) != expected:
            raise CoinfarmError(f"速种坐标数{len(cells)}与预期{expected}不符，拒绝发出不完整批次")
        gap = float(cfg.get("tap_gap_seconds", 0.052))
        card_x, card_y = cfg["cards"]["imitater"]
        start_x, start_y = self.ui["start_wave"]
        parts = []
        for i, (x, y) in enumerate(cells):
            if i:
                parts.append(f"sleep {gap:g}")
            parts += [
                f"input tap {int(card_x)} {int(card_y)}",
                f"sleep {gap:g}",
                f"input tap {int(x)} {int(y)}",
            ]
        # 最后一格后的开战点击与整个批次同在一个Android shell内，不经过Python截图/OCR等待。
        parts.append(f"input tap {int(start_x)} {int(start_y)}")
        script = "; ".join(parts)
        t0 = time.monotonic()
        res = self._shell(script, timeout=20)
        trigger_at = time.monotonic()
        elapsed = trigger_at - t0
        if res.returncode != 0:
            raise CoinfarmError(f"三列连续速种脚本失败：{res.stderr[:200]!r}")
        # 区分设置的间隔和设备额外耗时，避免把正常的节奏调整报告成卡顿。
        warn_after = (len(cells) * 2 - 1) * gap + 1.5
        if elapsed > float(cfg.get("burst_warn_seconds", warn_after)):
            self.log(f"  ⚠ 三列速种批次耗时{elapsed:.3f}s偏长，可能受模拟器瞬时卡顿影响", level="warning")
        self.log(
            f"  ⚡ 三列同步速种并开战：单条ADB脚本连续{len(cells)}组灰卡→落点（{gap * 1000:g}ms均匀间隔），"
            f"末尾立即点右上角【开始战斗】，批次耗时{elapsed:.3f}s",
            level="success",
            data={"target_plants": len(cells), "tap_gap_seconds": gap, "gesture_seconds": round(elapsed, 3),
                  "sent_taps": len(cells) * 2 + 1, "shell_returncode": res.returncode},
        )
        return {
            "gesture_seconds": round(elapsed, 3), "target_plants": len(cells),
            "plants_observed": None, "tap_gap_seconds": gap, "sent_taps": len(cells) * 2 + 1,
            "strategy": "continuous_three_column_burst", "trigger_at": trigger_at,
            "columns": 3, "rows": 5,
        }

    def _record_plant_count(self, trigger: dict, rgb):
        """只用收集前的画面核对扣费。费用或读数不符时保留未知，不打断收币。"""
        before = trigger.get("sun_before")
        after = self.vision.read_sun(rgb).value if before is not None else None
        detected_cost = getattr(self, "_detected_sun_cost", None)
        cost = int(detected_cost or self.cfg.get("plant_sun_cost", 65))
        target = len(self.cfg["cells"])
        count = None
        if (isinstance(before, int) and isinstance(after, int)
                and 0 <= after < before and cost > 0):
            plants, remainder = divmod(before - after, cost)
            if not remainder and 0 < plants <= target:
                count = plants
        trigger.update(sun_after=after, verified_plants=count, plants_observed=count,
                       sun_cost=cost, sun_cost_source="card_ocr" if detected_cost else "config")
        label = f"{count}/{target} 株" if count is not None else "株数未确认"
        self.log(
            f"  🌱 种植核对：{label}（阳光 {before if before is not None else '?'} → "
            f"{after if after is not None else '?'}，每株 {cost}，来源：{'卡面OCR' if detected_cost else '配置回退'}）",
            level="success" if count == target else "warning",
            data={"sun_before": before, "sun_after": after, "verified_plants": count,
                  "sun_cost": cost, "sun_cost_source": "card_ocr" if detected_cost else "config"},
        )

    def _confirm_burst_start(self, trigger: dict):
        """开战时提示条会滞后消失。仅在连续两帧都明确仍在准备场时补点右上开战。"""
        limit = max(1, int(self.cfg.get("trigger_max_attempts", 4)))
        # 过早截屏会读到滚动中的阳光余额。此等待计入开战到第一遍收币的间隔。
        verify = max(0.0, float(self.cfg.get("trigger_verify_seconds", 1.1)))
        gap = max(0.0, float(self.cfg.get("trigger_retry_gap_seconds", 0.05)))
        # 和停止收尾一样，旧的视觉适配器没有按钮检测时绝不补点。
        has_button = getattr(self.vision, "has_start_wave_button", lambda _rgb: False)
        checks = trigger["start_checks"] = []
        for attempt in range(1, limit + 1):
            time.sleep(verify)
            ready_frames = 0
            for sample in range(3):
                if sample:
                    time.sleep(gap)
                self._assert_game_active()
                rgb = self.frame()
                button = has_button(rgb)
                banner, score = self.vision.is_ready_banner(rgb, 0.94)
                checks.append({"attempt": attempt, "button": button, "banner_score": round(score, 4)})
                if len(checks) == 1 and "sun_before" in trigger:
                    self._record_plant_count(trigger, rgb)
                if not button and not banner:
                    if len(checks) > 1:
                        self.log(f"  ✅ 已复核开战过渡，开始按钮和准备提示均已消失，补点 {attempt - 1} 次",
                                 data={"start_checks": checks})
                    return
                ready_frames = ready_frames + 1 if button and banner else 0
                if ready_frames >= 2:
                    break
            if ready_frames < 2 or attempt == limit or self._round_left() < verify + 5:
                self._raise_if_stop()
                shot = self._save("coinfarm_burst_not_accepted", rgb=rgb)
                self.log("  开战状态未确认，停止补点", level="warning", data={"start_checks": checks})
                raise CoinfarmError(
                    f"速种后未确认进入战斗（开战点击 {attempt} 次，按钮可见={button}，提示条分 {score:.3f}）；"
                    f"已停止操作，现场：{shot}"
                )
            self._raise_if_stop()
            self.log("  开战按钮和准备提示连续可见，仅补点右上角【开始战斗】", level="warning")
            self._tap(*self.ui["start_wave"], why="准备场连续两帧仍在，补点开战")
            trigger["trigger_at"] = time.monotonic()
            trigger["sent_taps"] += 1

    def _run_sweeps(self) -> tuple[int, float]:
        sw = self.cfg["sweep"]
        ys = list(range(int(sw["y_start"]), int(sw["y_end"]) + 1, int(sw["y_step"])))
        xl, xr = int(sw["x_left"]), int(sw["x_right"])
        dur = int(sw["duration_ms"])
        parts = []
        for i, y in enumerate(ys):
            a, b = (xl, xr) if i % 2 == 0 else (xr, xl)
            parts.append(f"input swipe {a} {y} {b} {y} {dur}")
        t = time.monotonic()
        res = self._shell("; ".join(parts), timeout=50)
        if res.returncode != 0:
            raise CoinfarmError(f"划屏收集命令失败：{res.stderr[:200]!r}")
        return len(ys), time.monotonic() - t

    def _collect_until_stable(self, trigger_at: float, round_no: int,
                              fail_fast_missed_trigger: bool = False) -> dict:
        cfg = self.cfg
        # 速种后金币逐行出现。首遍过早会漏掉最后一波，导致再扫三到四遍。
        delay = float(cfg.get("start_delay_seconds", 3.6))
        wait = delay - (time.monotonic() - trigger_at)
        if wait > 0:
            time.sleep(wait)
        max_cycles = int(cfg.get("max_collect_cycles", 8))
        stable_required = int(cfg.get("stable_samples", 1))
        last_fp = None
        stable = 0
        cycles = []
        final = None
        first = None
        total_strokes = 0
        evidence = ""
        rejected_all = []
        before_round = self.last_known_balance
        yield_cap = int(cfg.get("round_yield_cap", 5000))
        # 一次“完成轮”可能经历了多次漏中重试，期间实际到账会累计。5,000只描述正常单次金色收益，
        # 不能再用作“相对本轮起点最多只能涨5,000”的硬上限，否则会把真实到账误判成OCR异常。
        max_retry_gain = yield_cap * (1 + int(cfg.get("max_golden_trigger_retries", 8)))

        def plausible(r):
            """按完整性过滤滚动半截读数；允许重试期间累计多轮真实收益。"""
            if not r.present or r.value is None:
                return False
            if before_round is None:
                return True
            delta = int(r.value) - int(before_round)
            return 0 <= delta <= max_retry_gain

        round_limit = self.round_deadline if self.round_deadline is not None else float("inf")
        for cycle in range(1, max_cycles + 1):
            self._assert_game_active()
            # 不再启动可能跨过单轮时间预算的划屏周期，给暂停留余量。
            if round_limit != float("inf") and round_limit - time.monotonic() < 5.0:
                self.log(f"  ⚠ 第{round_no}轮接近{self.cfg.get('round_timeout_seconds', 60)}s预算，停止追加收集周期", level="warning")
                break
            strokes, elapsed = self._run_sweeps()
            total_strokes += strokes
            time.sleep(float(cfg.get("sweep_settle_seconds", 0.12)))
            rgb = self.frame()
            self._assert_game_active()
            reading = self.vision.read_counter(rgb)
            rejected = []
            if (before_round is not None and reading.present
                    and not (last_fp is not None and reading.fingerprint == last_fp)):
                # 截图可能在金币数字仍逐位滚动时命中（历史日志出现 6704、64,124 等半截值）。
                # 先短轮询到“两个连续帧都是同一组完整数字”，再交给跨周期稳定计数；
                # 不完整读数仅记入审计，绝不充当 first/final，更不用于收益。
                poll = float(cfg.get("counter_confirm_interval_seconds", 0.14))
                confirm_deadline = time.monotonic() + float(cfg.get("counter_confirm_window_seconds", 2.0))
                last_valid = None
                same = 0
                while True:
                    if plausible(reading):
                        if last_valid is not None and reading.fingerprint == last_valid.fingerprint:
                            same += 1
                        else:
                            same = 1
                        last_valid = reading
                        last_valid_rgb = rgb
                        if same >= 2:
                            break
                    elif reading.present:
                        rejected.append({"text": reading.text or "?", "value": reading.value})
                    if not reading.present:
                        break
                    if time.monotonic() >= confirm_deadline:
                        break
                    time.sleep(poll)
                    rgb = self.frame()
                    reading = self.vision.read_counter(rgb)
                if last_valid is not None:
                    reading = last_valid
                    rgb = last_valid_rgb
                if rejected:
                    rejected_all.extend(
                        {"cycle": cycle, **item} for item in rejected
                    )
            accepted = plausible(reading)
            if accepted:
                if first is None:
                    first = reading
                    # 留一张右下角金币读数实际可见的证据帧。
                    evidence = self._save(f"coinfarm_round{round_no:02d}_coins_visible", rgb=rgb)
                if last_fp is not None and reading.fingerprint == last_fp:
                    stable += 1
                else:
                    stable = 0
                last_fp = reading.fingerprint
                final = reading
            elif not reading.present and last_fp is not None:
                # 计数条只在新金币入账时显示；收完一轮后消失也表示不再变化。
                stable += 1
                # 实机确认：完整终值在第一周期已读出，第二周期19条划屏后计数条消失，
                # 说明金币已收完，可以立刻收手进入下一轮，不再白扫第三周期。
                # 只有“划完完整周期后消失”才直接收稳；若第二周期仍显示同值，继续按
                # stable_samples=2 再确认一个周期，避免把暂时相同的读数当作终值。
                if (bool(cfg.get("finish_on_counter_disappeared", True))
                        and cycle >= 2 and stable < stable_required):
                    stable = stable_required
            elif reading.present:
                # 仍是滚动中的不完整读数：本周期不算确认，也不覆盖已见到的完整终值。
                stable = 0
            raw_spin = reading.text or ("已消失" if not reading.present and last_fp else "未出现")
            if reading.present and not accepted:
                raw_spin = f"{raw_spin}（不完整/过渡读数，忽略）"
            cycles.append(
                {
                    "cycle": cycle, "strokes": strokes, "seconds": round(elapsed, 2),
                    "present": reading.present, "counter": reading.text or None,
                    "value": reading.value, "fingerprint": reading.fingerprint, "stable": stable,
                    "accepted": accepted, "rejected_readings": rejected,
                    "since_trigger": round(time.monotonic() - trigger_at, 2),
                }
            )
            self.log(
                f"  收集第 {cycle} 轮：{strokes} 条划屏耗时 {elapsed:.2f}s；"
                f"右下角金币={raw_spin}；"
                f"稳定计数={stable}/{stable_required}（触发后 {time.monotonic() - trigger_at:.1f}s）",
                data=cycles[-1],
            )
            if fail_fast_missed_trigger and cycle == 1 and first is None and last_fp is None:
                self._assert_game_active()
                shot = self._save(f"coinfarm_round{round_no:02d}_golden_window_missed")
                raise TriggerMissedError(
                    f"第 {round_no} 轮首周期19条水平扫线后完全没有金币计数；判定金色增产窗口漏中，准备安全重开本轮。现场：{shot}"
                )
            if last_fp is not None and stable >= stable_required:
                break
            # 停止请求只在“金币稳定并暂停之后”生效，保证当前轮已收集的收益
            # 已经入账且不会把僵尸仍在进攻的战场留给用户。
        if last_fp is None:
            shot = self._save(f"coinfarm_round{round_no:02d}_no_coin_counter")
            extra = ""
            if rejected_all:
                extra = f"；只见到不完整/不合理的滚动读数 {len(rejected_all)} 次，未拿它们当收益"
            raise CoinfarmError(f"第 {round_no} 轮划屏后未观察到完整金币计数{extra}；现场：{shot}")
        if stable < stable_required:
            shot = self._save(f"coinfarm_round{round_no:02d}_coins_not_settled")
            raise CoinfarmError(
                f"第 {round_no} 轮在 {self.cfg.get('round_timeout_seconds', 60):g}s 预算/最多{max_cycles}个收集周期内"
                f"金币读数尚未稳定（稳定计数{stable}/{stable_required}，最后读数{final.text if final else '已消失'}）；现场：{shot}"
            )
        if not evidence:
            evidence = self._save(f"coinfarm_round{round_no:02d}_coins_settled")
        self.log(f"  ✅ 金币读数已稳定：{final.text if final else '?'}；留证 {evidence}", level="success")
        return {
            "cycles": cycles, "strokes": total_strokes, "final_counter": final.text if final else None,
            "final_value": final.value if final else None,
            "fingerprint": final.fingerprint if final else last_fp,
            "first_counter": first.text if first else None,
            "evidence": evidence, "rejected_readings": rejected_all,
        }

    def _pause(self):
        for attempt in range(1, 3):
            self._tap(*self.ui["pause"], why="暂停")
            deadline = time.monotonic() + float(self.cfg.get("pause_timeout_seconds", 5))
            while time.monotonic() < deadline:
                time.sleep(0.3)
                self._assert_game_active()
                rgb = self.frame()
                if self.vision.has_pause_menu(rgb):
                    self.in_pause_menu = True
                    self.log("  ⏸ 已确认进入暂停菜单")
                    return rgb
            if self._is_loss_screen(self.frame()):
                shot = self._save("coinfarm_lost")
                raise CoinfarmError(f"未能暂停：画面疑似已被僵尸攻破；现场：{shot}")
        shot = self._save("coinfarm_pause_not_detected")
        raise CoinfarmError(f"点击暂停后未检测到暂停菜单；现场：{shot}")

    def _restart_to_chooser(self):
        self._raise_if_stop()
        self._assert_game_active()
        self._tap(*self.ui["restart"], why="暂停菜单重新开始")
        self.in_pause_menu = False
        self._tap_continue_when_settled(float(self.cfg.get("prompt_timeout_seconds", 25)), "重开后的通关提示·继续")
        rgb = self._wait_chooser_ready(float(self.cfg.get("chooser_timeout_seconds", 20)), "重开后的选择你的植物")
        self._raise_if_stop()
        self.log("  🔁 重新开始→继续→选卡页已稳定，复用上轮卡组")
        return rgb

    def _exit_to_map(self):
        if not self.in_pause_menu:
            rgb = self.frame()
            if not self.vision.has_pause_menu(rgb):
                self._pause()
        self._tap(*self.ui["return_map"], why="暂停菜单返回地图")
        self._wait_for(self.vision.has_exit_confirm, 4.0, "退出关卡确认窗")
        self._tap(*self.ui["confirm_exit"], why="确认退出关卡")
        self.in_pause_menu = False
        deadline = time.monotonic() + 8.0
        rgb = None
        score = -1.0
        while time.monotonic() < deadline:
            time.sleep(0.5)
            rgb = self.frame()
            self._assert_game_active()
            score, center = self.vision.map_node18(rgb)
            if score >= 0.72 and center is not None:
                break
        if rgb is None:
            rgb = self.frame()
        # 地图顶部是本次总收益的最终口径：用重试吸收转场，优先读回与上一轮末尾一致的数值。
        expected = self.last_known_balance
        bal, _ = self._read_map_balance_checked(minimum=self.run_baseline, expected=expected)
        if bal is None:
            bal = self.vision.read_map_balance(rgb)
        if bal.value is not None:
            if expected is not None and bal.value != expected:
                self.log(
                    f"  ⚠ 退出地图后的顶部金币 {bal.text} 与上一轮末尾读数 {expected} 不一致，以主世界地图实读为准",
                    level="warning",
                )
            self.last_known_balance = bal.value
        else:
            self.log("  ⚠ 已回到功夫世界地图，但顶部金币读数暂未识别；保留上一轮末尾的已验证读数", level="warning")
        self.log(
            f"  🗺 已退出关卡回到功夫世界地图；顶部金币读数：{bal.text or '未识别'}（节点分 {score:.2f}）"
        )
        return {"map_score": round(score, 3), "balance": bal.as_dict()}

    # ------------------------------------------------------------ main run

    def _finish_to_map_on_stop(self):
        """停止后的统一安全收尾：不开始新局、不重试；只处理已确认的界面。"""
        previous_suspended = self._stop_checks_suspended
        self._stop_checks_suspended = True
        try:
            deadline = time.monotonic() + float(self.cfg.get("stop_cleanup_timeout_seconds", 15.0))
            while time.monotonic() < deadline:
                self._assert_game_active()
                rgb = self.frame()
                if self.in_pause_menu or self.vision.has_pause_menu(rgb):
                    self.in_pause_menu = True
                    return self._exit_to_map()
                if self._is_real_continue_prompt(rgb):
                    time.sleep(float(self.cfg.get("continue_settle_seconds", 0.6)))
                    rgb = self.frame()
                    if self._is_real_continue_prompt(rgb):
                        self._tap(*self.ui["continue"], why="停止收尾：通关提示稳定后继续")
                        self._wait_chooser_ready(
                            float(self.cfg.get("chooser_timeout_seconds", 20)), "停止收尾后的选择你的植物"
                        )
                    continue
                has_start_wave = getattr(self.vision, "has_start_wave_button", lambda _rgb: False)
                if (self.vision.has_chooser(rgb) or has_start_wave(rgb)
                        or self.vision.is_ready_banner(rgb, 0.95)[0]):
                    self._tap(*self.ui["pause"], why="选植物/准备界面右上暂停（停止收尾）")
                    pause_deadline = time.monotonic() + float(self.cfg.get("pause_timeout_seconds", 5))
                    found = False
                    while time.monotonic() < pause_deadline:
                        time.sleep(0.25)
                        probe = self.frame()
                        if self.vision.has_pause_menu(probe):
                            found = True
                            break
                    if found:
                        self.in_pause_menu = True
                        return self._exit_to_map()
                    continue
                score, _center = self.vision.map_node18(rgb)
                if score >= 0.72:
                    return {"already_on_map": True, "map_score": round(score, 3)}
                # 已开战的当前局在 _collect_until_stable 返回/抛错前已经完成结算；
                # 这里只补暂停，不继续收集，更不开启下一局。
                self._pause()
                self.in_pause_menu = True
                return self._exit_to_map()
            shot = self._save("coinfarm_stop_cleanup_unknown")
            raise CoinfarmError(
                f"收到停止请求后仍无法确认安全返回地图的界面，已停止盲点并保留现场：{shot}"
            )
        finally:
            self._stop_checks_suspended = previous_suspended

    def _recover_game_to_chooser(self):
        """崩溃后重新打开游戏、回地图对账并重新进入第18天选卡页。"""
        from ..framework.runtime import TaskCancelled
        from ..modules.open_game import OpenGame

        try:
            opened = OpenGame(self.ctx).run()
        except TaskCancelled as exc:
            raise _StopRequested(str(exc)) from exc
        if not opened:
            raise CoinfarmError("重新打开游戏后未能到达稳定主页")
        self._stop_checks_suspended = False
        self.in_pause_menu = False
        self.round_deadline = None
        self._assert_game_active()
        self.log("  ♻ 游戏已重新打开到稳定主页，正在返回功夫世界第18天并重试当前进度")
        center = self.ensure_level18_on_map(refresh_baseline=False)
        rgb = self._enter_level(center)
        self.in_pause_menu = False
        self._assert_game_active()
        return rgb

    def _execute_round(self, round_no: int, pct: float) -> dict:
        """执行一轮；漏中仅在仍处于正常游戏前台时重试，停止请求不开启下一局/下一次重试。"""
        manual_start = self._lineup_info.get("manual") and not self._lineup_info["confirmed"]
        if manual_start:
            sun_before = self._wait_manual_start()
        round_start = time.monotonic()
        self.round_no = round_no
        golden_retries = []
        attempt_records = []
        max_golden_retries = int(self.cfg.get("max_golden_trigger_retries", 2))
        for attempt_index in range(max_golden_retries + 1):
            self._raise_if_stop()
            attempt_started = time.monotonic()
            self.round_deadline = attempt_started + float(self.cfg.get("round_timeout_seconds", 60.0))
            if attempt_index == 0:
                self.log(f"━━━ 第 {round_no} 轮开始 ━━━", level="info")
            else:
                self.log(
                    f"━━━ 第 {round_no} 轮：金色窗口漏中后的第{attempt_index}/{max_golden_retries}次自动重试 ━━━",
                    level="warning",
                )
            if manual_start and attempt_index == 0:
                self.on_progress(pct, f"第 {round_no} 轮：人工选卡完成，等待种植解锁")
                self._wait_setup_unlock()
            else:
                self.on_progress(pct, f"第 {round_no} 轮：等待可种植提示" + ("（重试）" if attempt_index else ""))
                sun_before = self._start_setup()
            self._raise_if_stop()
            self._assert_game_active()
            trigger = self._burst_and_trigger(round_no)
            trigger["sun_before"] = sun_before
            self._confirm_burst_start(trigger)
            self.on_progress(pct + 2, f"第 {round_no} 轮：强化触发，划屏收集金币")
            try:
                collect = self._collect_until_stable(
                    trigger["trigger_at"], round_no, fail_fast_missed_trigger=True,
                )
            except TriggerMissedError as exc:
                attempt_records.append({
                    "attempt": attempt_index + 1, "result": "golden_window_missed",
                    "seconds": round(time.monotonic() - attempt_started, 2),
                })
                golden_retries.append({
                    "attempt": attempt_index + 1, "reason": "first_sweep_no_coin",
                    "message": str(exc), "seconds": round(time.monotonic() - attempt_started, 2),
                    "plants_before": trigger.get("verified_plants"),
                })
                if self.should_stop():
                    self.log(
                        f"  🛑 收到停止请求：第{round_no}轮已经开战的当前局结算不再重试，暂停后返回地图",
                        level="warning",
                    )
                    raise _StopRequested("漏中重试循环收到停止请求")
                if attempt_index >= max_golden_retries:
                    raise
                self.log(
                    f"  ♻ 第{round_no}轮本次未出现金币爆发（普通阳光局），已保留证据；"
                    f"安全暂停→重开→回稳定选卡后自动重试，本次不记为失败轮次",
                    level="warning",
                )
                self.on_progress(pct + 3, f"第 {round_no} 轮：漏中金色窗口，自动重开重试")
                if not self.vision.has_pause_menu(self.frame()):
                    self._pause()
                self._raise_if_stop()
                self._restart_to_chooser()
                continue
            attempt_records.append({
                "attempt": attempt_index + 1, "result": "golden_coin_window_ok",
                "seconds": round(time.monotonic() - attempt_started, 2),
            })
            break

        value = collect["final_value"]
        before = self.last_known_balance
        gained = value - before if (value is not None and before is not None) else None
        if value is not None:
            self.last_known_balance = value
        # 确认到账后先落一次余额，后续暂停/重开即使被手动打断也能保留已到账收益。
        self._checkpoint()
        self.round_deadline = None
        self.on_progress(pct + 5, f"第 {round_no} 轮：金币已稳定，暂停结算")
        self._pause()
        return {
            "round": round_no,
            "duration_seconds": round(time.monotonic() - round_start, 2),
            "round_budget_seconds": float(self.cfg.get("round_timeout_seconds", 60.0)),
            "gesture": trigger,
            "collection": collect,
            "attempt_records": attempt_records,
            "golden_retries": golden_retries,
            "coin_balance_before": before,
            "coin_balance_after": value,
            "coins_gained": gained,
            "counter_text": collect["final_counter"],
        }

    def run(self, rounds: int | None = None, *, manual_lineup: bool = False,
            manual_confirmed: bool = False) -> dict:
        raw_rounds = self.cfg.get("rounds_default", 0) if rounds is None else rounds
        if isinstance(raw_rounds, bool) or not isinstance(raw_rounds, int):
            raise CoinfarmError("rounds 必须是整数：0 表示连续直到手动停，或 1..上限")
        total_rounds = int(raw_rounds)
        if total_rounds < 0 or total_rounds > int(self.cfg.get("rounds_max", 30)):
            raise CoinfarmError(f"rounds 必须是 0（连续直到手动停）或 1..{self.cfg.get('rounds_max', 30)}")
        self._requested_rounds = total_rounds
        self._deck_checked = False
        self._lineup_info = (
            {"manual": True, "confirmed": manual_confirmed}
            if manual_lineup else {"prepared": False, "reused_saved": False, "filled_count": 0}
        )
        self._records = []
        self._completed = 0
        self._exit_info = {}
        self._stopped_by_user = False
        self._crash_recoveries = 0
        self._run_t0 = time.monotonic()
        self._stop_checks_suspended = False
        self.round_deadline = None
        self.in_pause_menu = False
        self.last_known_balance = None
        self.run_baseline = None
        self.last_result = None
        self.log("金币工坊启动：目标功夫世界第18天，卡组要求原始向日葵→变身茄子→白萝卜")
        max_recoveries = max(0, int(self.cfg.get("max_crash_recoveries", 1)))
        try:
            while True:
                try:
                    return self._run_once(total_rounds, resume=self._crash_recoveries > 0)
                except CoinfarmGameGoneError as exc:
                    if self._crash_recoveries >= max_recoveries:
                        message = (
                            f"游戏崩溃后已重新打开尝试{max_recoveries}次仍无效，已停止任务：{exc}"
                        )
                        self.log("❌ " + message, level="error")
                        raise CoinfarmError(message) from exc
                    self._crash_recoveries += 1
                    self.log(
                        f"  ♻ 检测到游戏崩溃/进程被关闭：第{self._crash_recoveries}/{max_recoveries}次重新打开游戏，"
                        f"保留已完成{self._completed}轮并重试当前轮",
                        level="warning",
                    )
                    pct = (10 + self._completed * 82.0 / total_rounds) if total_rounds else min(92.0, 10 + self._completed * 8.0)
                    self.on_progress(pct, "游戏异常退出，正在重新打开并重试当前轮")
                    try:
                        self._recover_game_to_chooser()
                    except _StopRequested:
                        self._stopped_by_user = True
                        self._exit_info = {"stopped_during_recovery": True}
                        self._checkpoint()
                        self.on_progress(100, "已停止：游戏重开恢复过程中收到停止请求")
                        self.log("🛑 已停止：游戏重开恢复过程中收到停止请求，不再继续重试", level="warning")
                        return self._build_result()
                    except Exception as recover_exc:
                        message = f"游戏崩溃后重新打开或返回关卡失败，已停止任务：{recover_exc}"
                        self.log("❌ " + message, level="error")
                        raise CoinfarmError(message) from recover_exc
                    self._checkpoint()
                    continue
        except _StopRequested:
            self._stopped_by_user = True
            self._exit_info = {"stopped_before_gameplay": True}
            self._checkpoint()
            return self._build_result()
        finally:
            self.round_deadline = None
            self._checkpoint()

    def _run_once(self, total_rounds: int, *, resume: bool = False) -> dict:
        t0 = self._run_t0
        if not resume:
            self.on_progress(4, "定位功夫世界第18天")
            rgb = self.frame()
            in_chooser_already = self.vision.has_chooser(rgb)
            if in_chooser_already:
                self.log(
                    "  当前已在选植物界面：先安全退回主世界地图，实时重读金币余额作为本次统计起点"
                    "（不沿用上一次任务的旧余额）"
                )
                self.on_progress(4.5, "先回主世界地图读取本次起始金币")
                if not self.vision.has_pause_menu(rgb):
                    self._tap(*self.ui["pause"], why="选植物界面右上暂停（先回地图校准本次起始金币）")
                    pause_deadline = time.monotonic() + float(self.cfg.get("pause_timeout_seconds", 5))
                    while time.monotonic() < pause_deadline:
                        time.sleep(0.25)
                        rgb = self.frame()
                        if self.vision.has_pause_menu(rgb):
                            self.in_pause_menu = True
                            break
                    if not self.in_pause_menu:
                        shot = self._save("coinfarm_start_baseline_pause_not_found")
                        raise CoinfarmError(
                            "开始前回地图校准余额：在选植物界面点暂停后未识别到暂停菜单，未盲点返回地图；"
                            f"现场：{shot}"
                        )
                self._stop_checks_suspended = True
                try:
                    self._exit_to_map()
                finally:
                    self._stop_checks_suspended = False
                rgb = self.frame()
            elif self.vision.has_pause_menu(rgb):
                self.in_pause_menu = True
                self.log("  当前在暂停菜单：先安全返回主世界地图，实时重读金币余额作为本次统计起点")
                self._stop_checks_suspended = True
                try:
                    self._exit_to_map()
                finally:
                    self._stop_checks_suspended = False
                rgb = self.frame()
            self.on_progress(5, "在主世界地图实时重读金币余额，重置本次统计起点")
            center = self.ensure_level18_on_map()
            if self.run_baseline is None:
                # ensure_level18_on_map 内已强制重新读取；此处为防御性校验，绝不回退到旧账本。
                self._refresh_run_baseline()
            self.on_progress(7, "进入第18天选植物")
            rgb = self._enter_level(center)
            if self._lineup_info.get("manual"):
                if self._lineup_info["confirmed"]:
                    self.log("  续跑沿用此前人工确认的卡组，跳过识别")
                    reader = getattr(self.vision, "read_deck_sunflower_cost", None)
                    deck_cost = reader(rgb) if callable(reader) else None
                    if deck_cost is not None:
                        self._detected_sun_cost = deck_cost
                        self.log(f"  💰 已从左侧原始向日葵卡面读取阳光费用：{deck_cost}")
            elif not self.should_stop():
                self.on_progress(8, "检查并准备原始向日葵 / 变身茄子 / 白萝卜卡组")
                rgb, self._lineup_info = self._ensure_seed_lineup(rgb)
                if not self._lineup_info.get("prepared"):
                    # 新选卡组在 _ensure_seed_lineup 返回前已校验；复用旧卡组在这里补唯一一次启动校验。
                    self._verify_deck(rgb)
                self._deck_checked = True
                self.log("  ✅ 启动时卡组校验完成：本次运行仅检查这一次，后续各轮不再重复读卡槽")
            self._checkpoint()
        else:
            self.log(
                f"  ▶ 已从重新打开后的功夫世界第18天选卡界面继续，保留已完成{self._completed}轮，"
                "当前余额已按地图顶部读数对账"
            )

        stopped = self._stopped_by_user
        try:
            while total_rounds == 0 or self._completed < total_rounds:
                if self.should_stop():
                    stopped = True
                    self.log("  收到停止请求，不再开始新一轮")
                    break
                if total_rounds:
                    pct = 10 + self._completed / total_rounds * 82
                else:
                    pct = min(92.0, 10 + self._completed * 8.0)
                try:
                    record = self._execute_round(self._completed + 1, pct)
                except _StopRequested:
                    stopped = True
                    self.log("  收到停止请求：不再开始新一轮或下一次重试", level="warning")
                    break
                self._completed += 1
                self._records.append(record)
                self._stopped_by_user = stopped
                self._checkpoint()
                self.log(
                    f"✅ 第 {self._completed} 轮完成：右下角金币 {record['counter_text'] or '?'}，"
                    f"本轮读数增量 {('+' + str(record['coins_gained'])) if record['coins_gained'] is not None else '未知'}，"
                    f"本轮用时 {record['duration_seconds']:.1f}s",
                    level="success", data=record,
                )
                self.round_deadline = None
                golden_retries = record.get("golden_retries") or []
                attempt_records = record.get("attempt_records") or []
                if golden_retries:
                    self.log(
                        f"  ℹ 本轮共{len(golden_retries)}次金色窗口漏中并自动重开；最终成功尝试{attempt_records[-1]['seconds']:.1f}s，"
                        f"整轮含重试总耗时{record['duration_seconds']:.1f}s（重试期间到账已累计对账）",
                        level="warning", data={"golden_retries": golden_retries, "attempt_records": attempt_records},
                    )
                if total_rounds and self._completed >= total_rounds:
                    break
                if self.should_stop():
                    stopped = True
                    self.log("  收到停止请求，不再开始新一轮")
                    break
                try:
                    self._restart_to_chooser()
                except _StopRequested:
                    stopped = True
                    self.log("  收到停止请求：中止重开流程并准备返回地图", level="warning")
                    break

            self._stopped_by_user = stopped
            self.on_progress(95, "收到停止请求，正在安全收尾回地图" if stopped else "暂停并安全退出到功夫世界地图")
            self._stop_checks_suspended = True
            self._exit_info = self._finish_to_map_on_stop()
            self._checkpoint()
        except (CoinfarmInterruptedError, CoinfarmGameGoneError):
            self._stopped_by_user = stopped
            self._checkpoint()
            raise
        except Exception:
            self._stopped_by_user = stopped
            # 异常若仍在可暂停战斗，只做安全暂停；已离开游戏或已进入停止收尾时禁止再盲点。
            if not self._stop_checks_suspended:
                try:
                    self._assert_game_active()
                    probe = self.frame()
                    if not self.in_pause_menu and not self.vision.has_pause_menu(probe) and not self._is_loss_screen(probe):
                        self._pause()
                except Exception:
                    pass
            raise
        finally:
            self._stop_checks_suspended = False
            self.round_deadline = None

        result = self._build_result()
        if stopped:
            self.on_progress(100, "已停止：已安全返回功夫世界地图")
            self.log(
                f"🛑 金币工坊已按用户请求停止：完成 {self._completed} 轮，累计增加金币 "
                f"{('+' + str(result['coins_gained'])) if result['coins_gained'] is not None else '未知'}，"
                "已安全回到功夫世界地图",
                level="success", data=result,
            )
        else:
            self.on_progress(100, "金币工坊任务完成")
            self.log(
                f"🏁 金币工坊结束：完成 {self._completed} 轮，累计增加金币 "
                f"{('+' + str(result['coins_gained'])) if result['coins_gained'] is not None else '未知'}，"
                "已安全回到功夫世界地图",
                level="success", data=result,
            )
        self._checkpoint()
        return result
