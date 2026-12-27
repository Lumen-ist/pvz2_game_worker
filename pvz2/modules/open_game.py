"""模块 0：把游戏带到稳定主界面。

启动后的弹窗数量和种类每天都在变。这里按“观察到什么 → 只做对应的事”
循环，不猜未知画面的坐标：

    登录页 -> 官方登录
    标题页 -> 开始游戏
    金色关闭控件 -> 点它；下一轮重新看图
    主界面 -> 连续安静 N 秒才返回
    unknown -> 只等待转场；持续未知就留证失败，绝不盲点

点击后若同一个弹窗几乎原样留在原处，会有限重试，仍不变则报错而不是无限点。
"""

from __future__ import annotations

import time

import numpy as np

from ..errors import StepError
from ..framework.runtime import TaskCancelled
from ..module import Module, register
from ..popups import dismiss
from ..states import classify


def _signature(gray) -> np.ndarray:
    """稀疏灰度指纹：够判断“画面整体有没有变”，又不被小动画带偏。"""
    return gray[::16, ::16].copy()


def _same_control(a, b) -> bool:
    return (
        abs(a.x - b.x) <= 6
        and abs(a.y - b.y) <= 6
        and abs(a.width - b.width) <= 3
        and abs(a.height - b.height) <= 3
    )


@register
class OpenGame(Module):
    name = "open_game"
    title = "打开游戏到主界面"
    requires_home = False

    def run(self) -> bool:
        ctx = self.ctx
        t0 = time.monotonic()
        ctx.ensure_device()
        t_device = time.monotonic()
        self._ensure_process()
        t_process = time.monotonic()
        ok = self._reach_home()
        ctx.open_game_metrics = {
            "device_ready_seconds": round(t_device - t0, 2),
            "ensure_process_seconds": round(t_process - t_device, 2),
            "reach_home_seconds": round(time.monotonic() - t_process, 2),
            "total_seconds": round(time.monotonic() - t0, 2),
            "clicks": ctx.clicks,
        }
        return ok

    def _ensure_process(self):
        ctx = self.ctx
        pkg = ctx.cfg["game"]["package"]
        if ctx.adb.pidof(pkg):
            ctx.log("游戏进程已存在，直接接管")
            return
        component = f"{pkg}/{ctx.cfg['game']['activity']}"
        ctx.log(f"游戏未运行，启动 {component}")
        ctx.adb.start_activity(component)

    def _reach_home(self) -> bool:
        ctx = self.ctx
        startup = ctx.cfg.get("open_game", {})
        poll = float(startup.get("poll_seconds", ctx.timing["poll"]))
        quiet_seconds = float(startup.get("quiet_seconds", ctx.timing["quiet_seconds"]))
        action_settle = float(startup.get("action_settle_seconds", 0.6))
        action_retry = float(startup.get("action_retry_seconds", 4.0))
        popup_settle = float(startup.get("popup_settle_seconds", 0.8))
        orientation_poll = float(startup.get("orientation_poll_seconds", 0.25))
        guard = ctx.cfg.get("popup_guard", {})
        max_dismissals = int(guard.get("max_dismissals", 20))
        max_same_attempts = int(guard.get("max_same_attempts", 2))
        same_frame_delta = float(guard.get("same_frame_delta", 1.5))
        # 冷启动时加载插画/进度条也是 unknown，实测可持续二十多秒；
        # 这段只能是等待，不能当作弹窗去点。真正认不出的画面超时后仍会失败。
        unknown_grace = float(guard.get("unknown_grace_seconds", 40.0))
        home_min_mean = float(guard.get("home_min_mean", 75.0))
        orientation_grace = float(guard.get("orientation_grace_seconds", 12.0))

        start = time.monotonic()
        home_since = None
        unknown_since = None
        panel_tries = 0
        last_state = None
        dismissals = 0
        previous_control = None
        previous_signature = None
        unchanged_observations = 0
        last_delta = 0.0
        orientation_logged = False
        last_tap_state = None
        last_tap_at = 0.0
        title_taps = 0
        should_stop = getattr(ctx, "should_stop", None)

        while True:
            now = time.monotonic()
            if callable(should_stop) and should_stop():
                ctx.save_shot("open_game_cancelled")
                raise TaskCancelled("启动/接管收到取消请求；已在当前步骤停止，不再点击游戏。")
            if now - start > ctx.timing["deadline"]:
                raise StepError(
                    f"超时 {ctx.timing['deadline']}s 未到达稳定主界面"
                    f"（本次已关闭 {dismissals} 个弹窗）"
                )

            gray = ctx.frame(force=True)
            h, w = gray.shape
            expect = ctx.cfg["screen"]
            if (w, h) != (expect["width"], expect["height"]):
                # 刚点完启动，模拟器可能还停留在竖屏桌面，旋转需要一两秒。
                if now - start <= orientation_grace:
                    if not orientation_logged:
                        ctx.log(f"  等待游戏横屏：当前 {w}x{h} → {expect['width']}x{expect['height']}")
                        orientation_logged = True
                    time.sleep(orientation_poll)
                    continue
                ctx.check_resolution(gray)  # 超时后抛原有的清晰错误
            ctx.check_resolution(gray)
            rgb = ctx.rgb()
            evidence = {}
            state, score = classify(ctx.matcher, gray, ctx.threshold, rgb=rgb, evidence=evidence)

            if state != last_state:
                ctx.log(f"[{now - start:5.1f}s] 状态 = {state}  (score={score:.2f})")
                last_state = state
            if state != "title":
                title_taps = 0

            # 账号安全阻断：画面仍有标题页的开始按钮，但被“绑定设备”安全提示遮住。
            # 旧逻辑因此一直识别为title并重复点开始按钮。这里只识别并停下，不点
            # 确定/绑定设备/开始游戏，不尝试绕过账号验证。
            if state == "bind_device":
                shot = ctx.save_shot("open_game_bind_device_required")
                raise StepError(
                    "游戏提示“检测到您当前在新设备登录，请先点击主界面的绑定设备重新绑定之后再开始游戏”。"
                    "这是账号安全验证，程序不会自动点击绑定或绕过；已停止，未继续点【开始游戏】。"
                    f"请你在MuMu里手动完成绑定设备后重试。截图：{shot}"
                )

            # ---------------------------------------------------------- 弹窗
            if state.startswith("popup"):
                home_since = None
                unknown_since = None
                panel_tries = 0
                # classify刚完成通用叉号检测，复用同一帧结果，避免每个弹窗重复扫描2次。
                controls = evidence.get("controls") or ctx.close_controls()
                if not controls:
                    # 正常不会发生：popup 状态本身就是通用检测器给出的。
                    ctx.log("  ⚠ 判为弹窗但未定位到金色关闭控件，等待下一帧")
                    time.sleep(poll)
                    continue

                control = controls[0]
                signature = _signature(gray)
                if previous_control is not None and _same_control(control, previous_control):
                    if previous_signature is not None and previous_signature.shape == signature.shape:
                        last_delta = float(np.abs(signature - previous_signature).mean())
                    else:
                        last_delta = 999.0
                    unchanged_observations = (
                        unchanged_observations + 1 if last_delta < same_frame_delta else 1
                    )
                else:
                    unchanged_observations = 1
                    last_delta = 0.0

                if unchanged_observations > max_same_attempts:
                    shot = ctx.save_shot("popup_close_stuck")
                    raise StepError(
                        "弹窗关闭无效：同一位置/同尺寸的关闭控件已尝试点击 "
                        f"{max_same_attempts} 次，画面平均差仅 {last_delta:.2f}；"
                        f"为避免乱点已停止。截图：{shot}"
                    )

                dismissals += 1
                if dismissals > max_dismissals:
                    shot = ctx.save_shot("too_many_popups")
                    raise StepError(
                        f"已关闭 {max_dismissals} 个弹窗仍未稳定，疑似循环弹窗。截图：{shot}"
                    )
                if unchanged_observations > 1:
                    ctx.log(
                        f"  ↻ 弹窗几乎原样仍在（画面差 {last_delta:.2f}），"
                        f"重试 {unchanged_observations}/{max_same_attempts}"
                    )
                ctx.log(f"  [弹窗 #{dismissals}]")
                if not dismiss(ctx, "启动弹窗", settle_seconds=popup_settle, control=control):
                    if ctx.dry_run:
                        return False
                    raise StepError("关闭控件点击未被发出")
                previous_control = control
                previous_signature = signature
                continue

            # ---------------------------------------------------------- 登录/标题
            if state == "login":
                home_since = None
                unknown_since = None
                if last_tap_state == "login" and now - last_tap_at < action_retry:
                    time.sleep(poll)
                    continue
                login_mode = str(ctx.cfg.get("game", {}).get("login_mode", "official")).lower()
                if login_mode == "taptap":
                    ctx.tap_key("login_taptap", "【TapTap 登录】")
                else:
                    ctx.tap_key("login_official", "【官方登录】")
                last_tap_state = "login"
                last_tap_at = time.monotonic()
                # 轻量冷却只防连点；随后每 poll 秒重看，不再固定睡 6 秒。
                time.sleep(action_settle)
                continue

            if state == "title":
                home_since = None
                unknown_since = None
                if last_tap_state == "title" and now - last_tap_at < action_retry:
                    time.sleep(poll)
                    continue
                if title_taps >= 3:
                    shot = ctx.save_shot("open_game_title_stuck")
                    raise StepError(
                        f"已点击【开始游戏】{title_taps}次仍停在标题页，可能被未识别的新提示/网络/版本更新遮挡；"
                        f"为避免重复点击已停止。请查看当前MuMu画面，处理后在控制台重试。截图：{shot}"
                    )
                ctx.tap_key("start_game", "【开始游戏】")
                title_taps += 1
                last_tap_state = "title"
                last_tap_at = time.monotonic()
                time.sleep(action_settle)
                continue

            # ---------------------------------------------------------- 功能面板
            if state == "panel":
                home_since = None
                unknown_since = None
                panel_tries += 1
                if panel_tries > 6:
                    raise StepError("功能面板关不掉（已尝试 6 次）")
                if ctx.dry_run:
                    return False
                ctx.log(f"  检测到功能面板，尝试关闭（第 {panel_tries} 次）")
                ctx.close_panel(panel_tries - 1)
                time.sleep(1.2)
                continue

            # ---------------------------------------------------------- 主界面
            if state == "home":
                unknown_since = None
                panel_tries = 0
                gray_mean = float(gray.mean())
                if gray_mean < home_min_mean:
                    # 退出面板时的变暗过场也会命中 home 模板，不能把它算进静默窗。
                    home_since = None
                    time.sleep(poll)
                    continue
                if home_since is None:
                    home_since = now
                    ctx.log(
                        f"  已进入主界面，观察 {quiet_seconds:g}s "
                        "看是否还有延迟弹窗 ..."
                    )
                if now - home_since >= quiet_seconds:
                    ctx.log(
                        f"  ✅ 主界面已连续 {quiet_seconds:g}s 无弹窗"
                        f"（本轮关闭 {dismissals} 个）"
                    )
                    return True
                time.sleep(poll)
                continue

            # ---------------------------------------------------------- 转场/未知
            home_since = None
            panel_tries = 0
            if state == "splash":
                unknown_since = None
            elif state == "unknown":
                if unknown_since is None:
                    unknown_since = now
                elif now - unknown_since >= unknown_grace:
                    shot = ctx.save_shot("open_game_unknown")
                    raise StepError(
                        f"画面连续 {unknown_grace:.0f}s 无法识别（可能是未见过的新弹窗/皮肤）。"
                        f"为避免误点已停止，未盲点任何坐标；截图：{shot}"
                    )
                # 不再像旧版那样在未知画面点固定关闭点或按返回键。
            else:
                unknown_since = None

            time.sleep(poll)
