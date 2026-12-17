"""高适配、只领一次的每日签到状态机。

关键原则：
  * 不写死“第X天第几行第几列”；用月历今日高亮框颜色/形状连通域定位，奖励怎么换都不影响。
  * 不盲目点中间按钮。自动动作仅三类：主页签到入口、今日高亮格、游戏通用的暖金色圆形关闭X。
    若未知页面可能需要“领取/确定/购买”等无法确认语义的按钮，就停手保存截图，绝不猜。
  * 打开/点击本身就自动领取、弹礼物层、点格领取后再弹奖励层、已签过等流程都可走；
    同一次任务内不会重复点今日格；回报是否已确认绿勾/红点消失，否则记 uncertain 阻止当天再点。
"""
from __future__ import annotations

import time
from datetime import datetime

from ..errors import StepError
from .vision import analyze_calendar, red_badge


class SigninError(StepError):
    pass


class SigninController:
    def __init__(self, ctx, *, log=None, on_progress=None, sleep=time.sleep, observe_timeout=18.0):
        self.ctx = ctx
        self._base_log = log or getattr(ctx, "log", print)
        self.on_progress = on_progress or (lambda p, s: None)
        self.sleep = sleep
        self.observe_timeout = float(observe_timeout)
        self.result = {"status": "running", "claimed": False, "action_sent": False,
                       "verification": "pending", "events": [], "evidence": []}
        self._seq = 0
        self._evidence_seq = 0
        self._prev_rgb = None
        self._last_state_key = None
        self._last_evidence_mono = 0.0

    def log(self, msg, level="info", data=None):
        entry = {"seq": len(self.result["events"]) + 1, "at": datetime.now().astimezone().isoformat(timespec="seconds"),
                 "level": level, "message": str(msg)}
        if data is not None:
            entry["data"] = data
        self.result["events"].append(entry)
        try:
            self._base_log(str(msg), level=level, data=data)
        except TypeError:
            self._base_log(str(msg))

    def _evidence(self, tag):
        self._evidence_seq += 1
        name = f"signin_{self._evidence_seq:02d}_{tag}"
        try:
            path = self.ctx.save_shot(name)
        except Exception as exc:
            path = ""
            self.log(f"签到留证保存失败（不阻断只读观察）：{exc}", "warning")
        if path and path not in self.result["evidence"]:
            self.result["evidence"].append(path)
        return path

    def _read(self):
        gray = self.ctx.frame(force=True)
        rgb = self.ctx.rgb().copy()
        return rgb, gray

    def _classify(self, rgb, gray):
        cal = analyze_calendar(rgb)
        if cal["calendar"]:
            return "calendar", {"calendar": cal, "home_score": None}
        score, _ = self.ctx.matcher.match(gray, "home_signin")
        mean = float(gray.mean())
        if score >= 0.72 and mean >= 75.0:
            return "home", {"home_score": round(float(score), 3), "mean": round(mean, 1)}
        if mean < 35.0:
            return "dark_transition", {"home_score": round(float(score), 3), "mean": round(mean, 1)}
        return "overlay_or_other", {"home_score": round(float(score), 3), "mean": round(mean, 1)}

    def _observe_change(self, rgb, gray, tag, force=False):
        state, info = self._classify(rgb, gray)
        ck = (state, info.get("calendar", {}).get("today_checked"))
        delta = (self.ctx and 0.0) if self._prev_rgb is None else float(abs(rgb.astype("int16") - self._prev_rgb.astype("int16")).mean())
        if force or ck != self._last_state_key or (delta >= 1.5 and time.monotonic() - self._last_evidence_mono >= 1.4):
            self._last_evidence_mono = time.monotonic()
            path = self._evidence(tag)
            extra = {"screen": state, "frame_delta": round(delta, 2), "evidence": path}
            if state == "calendar":
                cal = info["calendar"]
                extra.update({"today_checked": cal["today_checked"], "frame": cal["frame"], "mark": cal["mark"]})
                self.log(
                    f"签到画面：月历今日框中心({cal['frame']['cx']:.0f},{cal['frame']['cy']:.0f})，"
                    f"框内绿勾={'有' if cal['today_checked'] else '无'}",
                    data=extra,
                )
            else:
                extra.update(info)
                if state == "home":
                    extra["badge"] = red_badge(rgb)
                    self.log(f"主页已稳定（入口分{info['home_score']:.3f}，红色提醒像素{extra['badge']['red_pixels']}）", data=extra)
                else:
                    self.log(f"识别到过渡/其他面板（{state}，亮度均值{info.get('mean')}）", data=extra)
            self._last_state_key = ck
        self._prev_rgb = rgb.copy()
        return state, info

    def _tap(self, x, y, why):
        self.result["action_sent"] = True
        self.log(f"👉 {why} @({int(x)},{int(y)})")
        ok = self.ctx.tap_xy(float(x), float(y), why)
        if not ok:
            raise SigninError(f"安全守卫拒绝了签到动作：{why} @({int(x)},{int(y)})")
        return True

    def _restore_home(self, state, rgb, gray):
        if state != "calendar":
            return
        controls = self.ctx.close_controls()
        if not controls:
            self.log("签到最后停在月历界面：未识别到通用安全关闭X，保留现场不盲点")
            return
        c = controls[0]
        self._tap(c.x, c.y, "签到完成后用通用暖金X收起月历（非领取/购买按钮）")
        self.sleep(0.8)
        rgb2, gray2 = self._read()
        state2, info2 = self._observe_change(rgb2, gray2, "home_after_calendar_close", force=True)
        self.result["final_screen"] = state2
        if state2 == "home":
            self.result["badge_after"] = red_badge(rgb2)

    def run(self) -> dict:
        rgb = gray = None
        try:
            self.on_progress(12, "读取稳定主页并定位签到入口")
            rgb, gray = self._read()
            state, info = self._observe_change(rgb, gray, "home_before", force=True)
            if state == "home" and info.get("mean", 0) < 75:
                self.sleep(0.8)
                rgb, gray = self._read()
                state, info = self._observe_change(rgb, gray, "home_wait_stable", force=True)
            if state != "home":
                raise SigninError(f"需要稳定游戏主页才可开始签到，当前识别为{state}；未点击任何东西")
            score, center = self.ctx.matcher.match(gray, "home_signin")
            badge_before = red_badge(rgb)
            self.result["entry"] = {"score": round(float(score), 3), "center": [round(float(center[0]), 1), round(float(center[1]), 1)],
                                    "badge_before": badge_before, "mean_before": info.get("mean")}
            if score < 0.72 or center is None:
                raise SigninError(f"主页签到入口模板分仅{score:.3f}，未达到安全定位阈值；不点固定坐标")
            self.log(f"主页签到入口定位 ({center[0]:.0f},{center[1]:.0f})，模板分{score:.3f}；红色提醒={badge_before['present']}",
                     data=self.result["entry"])
            self._tap(center[0], center[1], "签到：打开左上角签到入口（仅此一次）")
            self.result["clicked_entry"] = True
            wait_started = time.monotonic()
            action = None   # entry_auto / today_cell
            dismissals = 0
            last_control = None
            same_control_repeats = 0
            stable_home_after = 0
            entry_retry = 0
            while time.monotonic() - wait_started < self.observe_timeout:
                self.sleep(0.28)
                rgb, gray = self._read()
                tag = f"{action or 'after_entry'}_step"
                state, info = self._observe_change(rgb, gray, tag)
                self.result["last_screen"] = state
                if state == "calendar":
                    cal = info["calendar"]
                    if cal["today_checked"]:
                        new_claim = badge_before["present"] or action == "today_cell"
                        result = self.result
                        result.update({"status": "verified", "verification": "calendar_green_check", "claimed": bool(new_claim)})
                        if action == "entry_auto" or (action is None and badge_before["present"]):
                            result["method"] = "entry_auto_claimed_check_visible"
                        elif action == "today_cell":
                            result["method"] = "today_frame_click_then_check_visible"
                        else:
                            result["method"] = "already_signed_check_visible"
                            if not badge_before["present"]:
                                result["claimed"] = False
                                result["status"] = "already_verified"
                        self._restore_home(state, rgb, gray)
                        return self._finish(result)
                    if action is None:
                        # 打开月历后尚未签到：只点击视觉上高亮的“今天”框一次。
                        action = "entry_ready"
                        frame = cal["frame"]
                        self._tap(frame["cx"], frame["cy"], "签到：点击今日高亮框（位置由绿色框实时定位）")
                        action = "today_cell"
                        self.result["clicked_today_frame"] = [frame["cx"], frame["cy"]]
                        continue
                    if action == "today_cell":
                        # 已发过领取点击，只等待动画/绿勾，不重复点击，不猜其它按钮。
                        continue
                if state == "overlay_or_other":
                    action = action or "entry_auto"
                    controls = self.ctx.close_controls()
                    if controls and dismissals < 5:
                        c = controls[0]
                        sig = (round(float(c.x)), round(float(c.y)))
                        if sig == last_control:
                            same_control_repeats += 1
                        else:
                            same_control_repeats = 1
                            last_control = sig
                        if same_control_repeats <= 2:
                            self._evidence("reward_before_close")
                            self._tap(c.x, c.y, "签到奖励/提示层：仅点通用暖金圆形关闭X")
                            dismissals += 1
                            self.result["dismissals"] = dismissals
                            self.sleep(0.65)
                            continue
                    self.result.update({"status": "uncertain", "verification": "action_sent_but_unknown_overlay",
                                        "claimed": False, "unknown_overlay_evidence": self._evidence("unknown_overlay_no_safe_action")})
                    self.log(
                        "签到动作已发出，但当前层没有可确认的绿勾或通用安全关闭X；可能还有“领取/确定”等交互。"
                        "为避免误点广告/充值/购买，本版停手并保存现场，今日不再重复点击。",
                        "warning",
                    )
                    return self._finish(self.result)
                if state == "home":
                    badge_after = red_badge(rgb)
                    if action is None and entry_retry == 0 and dismissals == 0:
                        # 入口可能尚在加载/首次触摸被吞。仅当画面与点击前几乎一致才允许补点一次入口。
                        stable_home_after += 1
                        if stable_home_after >= 2 and abs(float(gray.mean()) - (self.result["entry"].get("mean_before") or 0)) < 100:
                            entry_retry += 1
                            self.log("签到入口首次点击后仍未离开主页，最多补点入口一次（不点其它坐标）", "warning")
                            self._tap(center[0], center[1], "签到：补点左上角入口一次")
                            wait_started = time.monotonic()
                            continue
                    if badge_before["present"] and not badge_after["present"]:
                        self.result.update({"status": "verified", "verification": "home_badge_cleared",
                                            "claimed": True, "method": "auto_claim_badge_cleared"})
                        return self._finish(self.result)
                    if action in ("entry_auto", "today_cell") and badge_after["present"]:
                        # 可能奖励层关闭后回到主页但尚未领取/动画未完成，再等；不重复点领取。
                        continue
            # 超时：如果点击过今日格/入口，今天可能已经领取，必须锁住同日重试。
            self.result.update({"status": "uncertain", "verification": "verification_timeout", "claimed": False,
                                "unknown_overlay_evidence": self._evidence("timeout")})
            self.log("签到观察超时，未确认到绿勾或提醒消失；保留全过程证据；若已点击领取动作，本日不再重复点。", "warning")
            return self._finish(self.result)
        except SigninError as exc:
            self.result.update({"status": "failed", "verification": "precondition_failed", "error": str(exc)})
            try:
                self._evidence("failed")
            except Exception:
                pass
            exc.result = self.result
            raise

    def _finish(self, result):
        result["final_screen"] = result.get("final_screen") or result.get("last_screen")
        self.on_progress(100, "签到流程结束")
        msg = {"verified": "签到成功并已确认今日绿勾/提醒消失", "already_verified": "今日已签到，绿勾已存在，未重复领取",
               "uncertain": "签到状态待确认，已保存证据"}.get(result.get("status"), result.get("status"))
        self.log("签到结果：" + msg, "success" if result.get("status") in ("verified", "already_verified") else "warning",
                 data={k: result.get(k) for k in ("status", "claimed", "method", "verification", "dismissals")})
        return result
