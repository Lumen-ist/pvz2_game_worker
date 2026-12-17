"""植物探险 UI 导航（只做打开、切页签、滚动；不决定要开始哪个植物）。"""

from __future__ import annotations

import time

from ..errors import StepError
from ..popups import dismiss


class AdventureUI:
    # 坐标均来自 1920×1080 实机校准；相比写死每个植物，这里只描述滚动后的页签位置。
    SIDEBAR_X = 450
    LIST_X = 1150
    TOP_TAB_Y = {1: 337, 2: 528, 3: 719, 4: 910}
    BOTTOM_TAB_Y = {7: 528, 8: 719, 9: 910}
    MID_TAB_Y = {5: 390, 6: 610}

    def __init__(self, ctx):
        self.ctx = ctx
        self._sidebar_zone = None

    def log(self, msg: str):
        self.ctx.log(msg)

    # ------------------------------------------------------------ frame/query

    def frame(self):
        gray = self.ctx.frame(force=True)
        self.ctx.check_resolution(gray)
        return self.ctx.rgb()

    def score(self, name: str) -> float:
        gray = self.ctx.frame(force=True)
        return float(self.ctx.matcher.match(gray, name)[0])

    def is_open(self) -> bool:
        return self.score("adv_anchor") >= 0.78

    # ------------------------------------------------------------ low-level input

    def swipe(self, x1, y1, x2, y2, duration=650, settle=0.4):
        self.ctx.adb.run(
            ["shell", "input", "swipe", str(x1), str(y1), str(x2), str(y2), str(duration)]
        )
        self.ctx._gray = None
        time.sleep(settle)

    def tap(self, x, y, why, check_guard: bool = True):
        return self.ctx.tap_xy(x, y, why, check_guard=check_guard)

    def _sleep(self, seconds):
        time.sleep(seconds)
        self.ctx._gray = None

    # ------------------------------------------------------------ open panel

    def ensure_open(self, allow_launch=True):
        """把画面带到植物探险主面板；已在面板上则零操作返回。"""
        ctx = self.ctx
        for attempt in range(4):
            gray = ctx.frame(force=True)
            ctx.check_resolution(gray)
            if self.is_open():
                return True
            # 活动/每日弹窗挡路：只关已验证的金色叉号。
            if ctx.close_controls():
                ctx.log("  [探险导航] 发现弹窗，先关闭")
                dismiss(ctx, "打开探险前的弹窗")
                continue
            daily_score = float(ctx.matcher.match(gray, "daily_anchor")[0])
            home_score = float(ctx.matcher.match(gray, "home_signin")[0])
            if daily_score >= ctx.threshold:
                # 已在日常面板，直接点击植物探险入口（以模板位置为准，不盲点）。
                ctx.log("  [探险导航] 已在日常面板，进入植物探险")
                ctx.tap_template("daily_anchor", "【植物探险】入口")
                for _ in range(12):
                    self._sleep(0.45)
                    if self.is_open():
                        return True
                continue
            if home_score >= ctx.threshold:
                ctx.log("  [探险导航] 已在主界面，打开【日常】")
                ctx.tap_key("home_daily", "打开【日常】")
                ok = ctx.wait_for("daily_anchor", timeout=4.0)
                if ok:
                    continue
                ctx.log("  [探险导航] 日常面板未出现，重试")
                continue
            if not allow_launch:
                raise StepError("当前不在主界面/日常/植物探险面板，且 allow_launch=False")
            # 登录/标题/开屏/其他：复用已实机验证的启动守卫，回到稳定主界面。
            from ..modules.open_game import OpenGame

            if not OpenGame(ctx).run():
                raise StepError("无法将游戏带到主界面")
        raise StepError("多次尝试后仍未能打开植物探险面板")

    # ------------------------------------------------------------ sidebar tabs

    def sidebar_top(self):
        if self._sidebar_zone == "top":
            return
        for _ in range(3):
            self.swipe(self.SIDEBAR_X, 337, self.SIDEBAR_X, 910, 520, 0.35)
        self._sleep(0.3)
        self._sidebar_zone = "top"

    def sidebar_bottom(self):
        if self._sidebar_zone == "bottom":
            return
        for _ in range(3):
            self.swipe(self.SIDEBAR_X, 910, self.SIDEBAR_X, 337, 520, 0.35)
        self._sleep(0.3)
        self._sidebar_zone = "bottom"

    def sidebar_middle(self):
        if self._sidebar_zone == "middle":
            return
        self.sidebar_bottom()
        self.swipe(self.SIDEBAR_X, 337, self.SIDEBAR_X, 528, 650, 0.55)
        self._sleep(0.4)
        self._sidebar_zone = "middle"

    def select_tab(self, tab: int):
        if not 1 <= tab <= 9:
            raise ValueError(f"页签编号必须 1..9，收到 {tab}")
        if tab <= 4:
            self.sidebar_top()
            y = self.TOP_TAB_Y[tab]
        elif tab <= 6:
            self.sidebar_middle()
            y = self.MID_TAB_Y[tab]
        else:
            self.sidebar_bottom()
            y = self.BOTTOM_TAB_Y[tab]
        self.tap(self.SIDEBAR_X, y, f"切换到第 {tab} 个世界页签")
        self._sleep(1.25)

    # ------------------------------------------------------------ right list

    def list_top(self):
        # 实测从底部两次下拉稳定回顶；已经是顶部时这两次只会到边界，无害。
        for _ in range(2):
            self.swipe(self.LIST_X, 420, self.LIST_X, 900, 430, 0.3)
        # 列表有惯性/淡入；实测刚滑到边界时按钮还会移动约 10px、高光也弱，
        # 等它停稳再截图，避免把最下面一行可开始误判成未知。
        self._sleep(1.15)

    def list_bottom(self):
        # 实测一次长上滑就能从顶部落到底部；再次长滑仍在底部。
        self.swipe(self.LIST_X, 900, self.LIST_X, 280, 900, 0.75)
        self._sleep(1.15)

    # ------------------------------------------------------------ dialog

    def close_dialog_or_panel(self, why="结束本次操作"):
        """只点通用金色 X；不按返回键、不点未知坐标。"""
        controls = self.ctx.close_controls()
        if not controls:
            return False
        c = controls[0]
        self.ctx.tap_xy(c.x, c.y, why)
        self._sleep(1.0)
        return True

    def close_after_task(self, why="植物探险任务完成，收起面板回主页"):
        """任务收尾：只有确认当前仍是植物探险主面板，才点它自己的安全关闭控件。

        不按系统返回键、不点次数/购买/开始/中止，也不对未知面板盲点。
        返回可达字典含 closed / verified / reason / clicked / evidence，供任务结果落库。
        """
        ctx = self.ctx
        try:
            if not self.is_open():
                return {"closed": False, "verified": False, "reason": "adventure_panel_not_open", "clicked": None}
            try:
                before = ctx.save_shot("adv_task_finished_before_close")
            except Exception:
                before = ""
            controls = ctx.close_controls()
            if controls:
                control = controls[0]
                x, y = int(round(control.x)), int(round(control.y))
                method = "warm_gold_close_control"
            else:
                score, center = ctx.matcher.match(ctx.frame(force=True), "adv_close_x")
                if score < getattr(ctx, "threshold", 0.75) or center is None:
                    return {"closed": False, "verified": False, "reason": "close_control_not_recognized",
                            "clicked": None, "before_evidence": before}
                x, y = int(round(center[0])), int(round(center[1]))
                method = "adv_close_x_template"
            if not self.tap(x, y, why):
                return {"closed": False, "verified": False, "reason": "close_tap_refused",
                        "clicked": [x, y], "method": method, "before_evidence": before}
            # 只点一次；先等面板退场，再等游戏通讯/过场结束回到真正可操作的主页。
            deadline = time.monotonic() + 4.5
            left_panel = False
            while time.monotonic() < deadline:
                self._sleep(0.3)
                if not self.is_open():
                    left_panel = True
                    break
            if not left_panel:
                try:
                    after = ctx.save_shot("adv_task_close_not_verified")
                except Exception:
                    after = ""
                ctx.log("  ⚠ 已点一次植物探险关闭X，但4.5秒内仍识别到面板；不盲点第二次，请检查画面。")
                return {"closed": False, "verified": False, "reason": "still_visible_after_close",
                        "clicked": [x, y], "method": method, "evidence": after, "before_evidence": before}
            # 实机观察：点X后先暗屏显示“服务器通讯中…”，此时home_signin分高但亮度仅14。
            # 只有亮度恢复≥75且主页模板合格且没有弹窗X，才允许报告后续可直接继续。
            home_deadline = time.monotonic() + 12.0
            last_home_score = 0.0
            last_mean = 0.0
            while time.monotonic() < home_deadline:
                gray = ctx.frame(force=True)
                last_mean = float(gray.mean())
                last_home_score = float(ctx.matcher.match(gray, "home_signin")[0])
                stable_home = (last_home_score >= getattr(ctx, "threshold", 0.75)
                               and last_mean >= 75.0 and not ctx.close_controls())
                if stable_home:
                    try:
                        after = ctx.save_shot("adv_task_finished_closed_home_ready")
                    except Exception:
                        after = ""
                    return {"closed": True, "verified": True, "home_ready": True,
                            "reason": "confirmed_left_adventure_panel_home_stable",
                            "clicked": [x, y], "method": method, "evidence": after, "before_evidence": before,
                            "home_score": round(last_home_score, 3), "gray_mean": round(last_mean, 1)}
                self._sleep(0.3)
            try:
                after = ctx.save_shot("adv_task_closed_home_not_stable")
            except Exception:
                after = ""
            ctx.log("  ⚠ 植物探险面板已收起，但12秒内未确认到稳定主页/无弹窗；后续任务请先恢复主页。")
            return {"closed": True, "verified": True, "home_ready": False,
                    "reason": "closed_home_not_confirmed_stable", "clicked": [x, y], "method": method,
                    "evidence": after, "before_evidence": before,
                    "home_score": round(last_home_score, 3), "gray_mean": round(last_mean, 1)}
        except Exception as exc:
            try:
                ctx.log(f"  ⚠ 植物探险收尾关闭未能确认：{exc}；不影响已落库结果，不盲点其它按钮。")
            except Exception:
                pass
            return {"closed": False, "verified": False, "reason": "cleanup_exception", "error": str(exc)}
