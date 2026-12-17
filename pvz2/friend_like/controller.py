"""主界面 → 日常 → 好友 → 一键点赞 → 复核变灰 → 稳定主界面。

只按实时模板命中的位置点击，不盲点底部导航。可点赞/已点赞的按钮形状和灰度
模板相同（都约0.99匹配），因此用按钮底色的金色像素数区分；2026-12-17实测：
可点8344，点击后0，阈值500。点击后不使用“灰度模板消失”作成功标准。
"""
from __future__ import annotations

import time

from ..colorops import golden_pixels
from ..states import classify

LIKE_BTN_BOX = {"x0": 1150, "y0": 960, "x1": 1470, "y1": 1050}
GOLD_AVAILABLE = 500


class FriendLikeError(RuntimeError):
    def __init__(self, message, result=None):
        super().__init__(message)
        self.result = result or {}


class FriendLikeController:
    def __init__(self, ctx, log=None, on_progress=None, sleep=time.sleep, clock=time.monotonic):
        self.ctx = ctx
        self.log = log or (lambda *args, **kwargs: None)
        self.on_progress = on_progress or (lambda *_: None)
        self.sleep = sleep
        self.clock = clock
        self.result = {"status": "running", "verification": "unconfirmed", "like_clicked": False,
                       "liked_confirmed": False, "entry": {}, "evidence": [], "home_verified": False}
        self._evidence_seq = 0

    def _read(self):
        gray = self.ctx.frame(force=True)
        rgb = self.ctx.rgb().copy()
        return rgb, gray

    def _evidence(self, tag):
        self._evidence_seq += 1
        try:
            path = self.ctx.save_shot(f"friend_like_{self._evidence_seq:02d}_{tag}")
        except Exception as exc:
            self.log(f"好友点赞留证保存失败（不阻断执行）：{exc}", level="warning")
            return ""
        if path:
            self.result["evidence"].append(path)
        return path

    def _gold(self, rgb):
        return golden_pixels(rgb, LIKE_BTN_BOX)

    def _is_home(self, rgb=None, gray=None):
        if gray is None:
            gray = self.ctx.frame(force=True)
            rgb = self.ctx.rgb().copy()
        state, score = classify(self.ctx.matcher, gray, self.ctx.threshold, rgb=rgb)
        return state == "home" and score >= self.ctx.threshold and float(gray.mean()) >= 75.0, state, float(score)

    def _return_home(self):
        """只点经过验证的好友面板X；验证连续两次稳定home，不把过渡帧当完成。"""
        outcome = {"attempted": True, "closed": False, "home_verified": False, "clicks": []}
        home_hits = 0
        deadline = self.clock() + 6.0
        while self.clock() < deadline:
            rgb, gray = self._read()
            is_home, state, score = self._is_home(rgb, gray)
            if is_home:
                home_hits += 1
                if home_hits >= 2:
                    outcome.update(closed=True, home_verified=True, state=state, home_score=round(score, 3),
                                   gray_mean=round(float(gray.mean()), 1))
                    self.result["home_verified"] = True
                    self._evidence("home_after")
                    self.log(f"  已回到稳定主页（入口匹配{score:.3f}，亮度均值{float(gray.mean()):.1f}）", level="success")
                    break
                self.sleep(0.22)
                continue
            home_hits = 0
            anchor_score, _ = self.ctx.matcher.match(gray, "friend_anchor")
            close_score, close_center = self.ctx.matcher.match(gray, "friend_close_x")
            if anchor_score >= self.ctx.threshold and close_score >= self.ctx.threshold and close_center is not None:
                self.ctx.tap_xy(close_center[0], close_center[1], "关闭好友面板", check_guard=False)
                outcome["closed"] = True
                outcome["clicks"].append([float(close_center[0]), float(close_center[1])])
                self.sleep(0.45)
                continue
            # 首页入场动画/亮度过渡：只读等稳定，不盲按返回键。
            self.sleep(0.25)
        if not outcome["home_verified"]:
            rgb, gray = self._read()
            is_home, state, score = self._is_home(rgb, gray)
            outcome.update(closed=False, state=state, home_score=round(score, 3), gray_mean=round(float(gray.mean()), 1))
            self.result["home_verified"] = False
            self._evidence("home_unverified")
            self.log(f"  ⚠ 好友流程结束但未确认稳定主页（{state}, 分{score:.3f}, 均值{float(gray.mean()):.1f}）；不盲按返回键", level="warning")
        self.result["screen_cleanup"] = outcome
        return outcome

    def _fail(self, message, verification="failed"):
        self.result["status"] = "failed"
        self.result["verification"] = verification
        self.result["error"] = message
        self._evidence("failed")
        if self.result.get("_entered_game_ui") and not self.result.get("screen_cleanup"):
            self._return_home()
        self.log("  ⚠ " + message, level="warning")
        raise FriendLikeError(message, result=self.result)

    def run(self) -> dict:
        ctx = self.ctx
        self.on_progress(4, "确认稳定游戏主页")
        deadline = self.clock() + 3.0
        while True:
            rgb, gray = self._read()
            is_home, state, score = self._is_home(rgb, gray)
            if is_home:
                break
            if self.clock() >= deadline:
                self.result["precondition"] = {"state": state, "home_score": round(score, 3), "gray_mean": round(float(gray.mean()), 1)}
                self._evidence("precondition_not_home")
                self._fail(f"需要稳定游戏主页才开始好友点赞，当前识别为{state}（入口匹配{score:.3f}）；未点击任何按钮")
            self.sleep(0.25)
        self.result["entry"]["home_score"] = round(score, 3)
        self._evidence("home_before")

        self.on_progress(12, "打开日常面板")
        ctx.tap_key("home_daily", "打开【日常】面板")
        self.result["_entered_game_ui"] = True
        if not ctx.wait_for("daily_anchor", timeout=4.0):
            self._fail("日常面板未打开：未找到已验证的日常内容锚点，不点击好友入口")
        self.log("  日常面板已打开")

        self.on_progress(25, "定位并点击好友")
        score, center = ctx.find("daily_friend")
        if score < ctx.threshold or center is None:
            self._fail(f"日常面板里未可靠定位到好友入口（score={score:.3f}）；不按旧坐标盲点")
        self.result["entry"]["daily_friend"] = {"score": round(float(score), 3), "center": [float(center[0]), float(center[1])]}
        if not ctx.tap_template("daily_friend", "日常 → 好友"):
            self._fail("好友入口点击被安全守卫拒绝")
        if not ctx.wait_for("friend_anchor", timeout=4.5):
            self._fail("好友面板未打开：好友标题锚点未出现")
        self.log("  好友面板已打开")

        self.on_progress(45, "读取一键点赞按钮：可点金色 / 已点赞灰")
        rgb, gray = self._read()
        like_score, like_center = ctx.matcher.match(gray, "friend_like_btn")
        anchor_score, _ = ctx.matcher.match(gray, "friend_anchor")
        if anchor_score < ctx.threshold or like_score < ctx.threshold or like_center is None:
            self._fail(f"好友面板已打开，但无法可靠定位【一键点赞】（标题{anchor_score:.3f}，按钮{like_score:.3f}）；未点击")
        gold_before = self._gold(rgb)
        self.result["entry"]["button"] = {"score": round(float(like_score), 3), "center": [float(like_center[0]), float(like_center[1])],
                                          "gold_before": gold_before, "threshold": GOLD_AVAILABLE}
        self._evidence("before_decision")
        self.log(f"  【一键点赞】金色像素={gold_before}（可点阈值{GOLD_AVAILABLE}）")

        if gold_before < GOLD_AVAILABLE:
            self.log("  ✅ 按钮已是灰色：今天此前已点赞，本次不点击一键点赞", level="success")
            self.result.update(status="already_liked", verification="button_gray_already_liked", liked_confirmed=True)
            self._evidence("already_liked")
            self.on_progress(80, "已是已点赞状态，关闭面板回主页")
            self._return_home()
            return self.result

        self.on_progress(55, "点击经过模板确认的【一键点赞】")
        self._evidence("before_like")
        if not ctx.tap_xy(like_center[0], like_center[1], "【一键点赞】", check_guard=False):
            self._fail("一键点赞点击未发出", verification="click_not_sent")
        self.result["like_clicked"] = True
        self.on_progress(68, "等待金色按钮变灰，确认点赞生效")
        gold_after = gold_before
        verified = False
        deadline = self.clock() + 5.0
        while self.clock() < deadline:
            self.sleep(0.35)
            rgb, gray = self._read()
            like_score, like_center = ctx.matcher.match(gray, "friend_like_btn")
            anchor_score, _ = ctx.matcher.match(gray, "friend_anchor")
            gold_after = self._gold(rgb)
            if anchor_score >= ctx.threshold and like_score >= ctx.threshold and gold_after < GOLD_AVAILABLE:
                verified = True
                break
        self.result["verification_data"] = {"gold_before": gold_before, "gold_after": gold_after,
                                             "gold_threshold": GOLD_AVAILABLE, "button_template": round(float(like_score), 3),
                                             "friend_anchor": round(float(anchor_score), 3)}
        self._evidence("after_like")
        self.log(f"  点赞后金色像素={gold_after}", level="info")
        if not verified:
            self.result["status"] = "failed"
            self.result["verification"] = "click_sent_unconfirmed"
            self.result["error"] = "已发出一键点赞点击，但限时内未确认按钮变灰；不重复点击，先安全关闭好友面板回主页，请人工核对"
            self.log("  ⚠ " + self.result["error"], level="warning")
            self._return_home()
            raise FriendLikeError(self.result["error"], result=self.result)
        self.result.update(status="verified_liked", verification="button_gold_to_gray", liked_confirmed=True)
        self.log("  ✅ 一键点赞已生效：按钮由金色变灰，好友心形同步变灰", level="success")

        self.on_progress(88, "关闭好友面板并确认稳定主页")
        self._return_home()
        return self.result
