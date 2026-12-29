"""创意庭院签到控制器：只做「进入 → 读两种货币 → 原样关闭返回」。

不会点创作、购买、领奖或其它按钮。竞技面板中的入口每次实时定位（位置可随
版本/活动变化，但始终在竞技弹窗矩形内）；关闭只点识别到的右上角 ×。
"""

from __future__ import annotations

import time

from ..states import classify
from .vision import (ARENA_FALLBACK_BOX, CY_ANCHOR_MIN_SCORE, CY_CLOSE_MIN_SCORE,
                     ENTRY_MIN_SCORE, currencies_ok, detect_arena_panel,
                     find_creative_entry, find_cy_anchor, find_cy_close,
                     read_currencies)


class CourtyardError(RuntimeError):
    def __init__(self, message, result=None):
        super().__init__(message)
        self.result = result or {}


class CourtyardController:
    def __init__(self, ctx, log=None, on_progress=None, sleep=time.sleep, clock=time.monotonic):
        self.ctx = ctx
        self.log = log or (lambda *args, **kwargs: None)
        self.on_progress = on_progress or (lambda *_: None)
        self.sleep = sleep
        self.clock = clock
        self.result = {
            "status": "running",
            "verification": "pending",
            "currencies": {
                "play": {"value": None, "text": "", "digits": "", "reason": "not_read"},
                "create": {"value": None, "text": "", "digits": "", "reason": "not_read"},
            },
            "entry": {},
            "clicked": {},
            "evidence": [],
            "home_verified": False,
        }
        self._evidence_seq = 0

    # ------------------------------------------------------------------ 基础

    def _read(self):
        gray = self.ctx.frame(force=True)
        rgb = self.ctx.rgb().copy()
        return rgb, gray

    def _evidence(self, tag):
        self._evidence_seq += 1
        try:
            path = self.ctx.save_shot(f"courtyard_{self._evidence_seq:02d}_{tag}")
        except Exception as exc:
            self.log(f"创意庭院留证保存失败（不阻断执行）：{exc}", level="warning")
            return ""
        if path:
            self.result["evidence"].append(path)
        return path

    def _is_home(self, rgb, gray):
        state, score = classify(self.ctx.matcher, gray, self.ctx.threshold, rgb=rgb)
        at_home = state == "home" and score >= self.ctx.threshold and float(gray.mean()) >= 75.0
        return at_home, state, float(score)

    def _arena_panel(self, rgb, gray):
        """先按弹窗紫色矩形定位；极少数换皮情况下才用已存 arena_anchor 兜底确认。"""
        panel = detect_arena_panel(rgb)
        if panel:
            return panel
        try:
            score, _center = self.ctx.matcher.match(gray, "arena_anchor")
        except Exception:
            score = -1.0
        if score >= self.ctx.threshold:
            x0, y0, x1, y1 = ARENA_FALLBACK_BOX
            return {"x0": x0, "y0": y0, "x1": x1, "y1": y1,
                    "width": x1 - x0, "height": y1 - y0, "fallback_anchor_score": round(float(score), 3)}
        return None

    def _tap(self, x, y, why, check_guard=True):
        ok = self.ctx.tap_xy(float(x), float(y), why, check_guard=check_guard)
        if ok:
            self.result["clicked"].setdefault("points", []).append(
                {"why": why, "xy": [round(float(x), 1), round(float(y), 1)]})
        return ok

    # ---------------------------------------------------------------- 进入

    def _wait_panel(self, timeout=4.0):
        deadline = self.clock() + timeout
        rgb = gray = None
        while self.clock() < deadline:
            self.sleep(0.28)
            rgb, gray = self._read()
            panel = self._arena_panel(rgb, gray)
            if panel:
                return rgb, gray, panel
        return None

    def _open_arena(self):
        for attempt in range(2):
            rgb, gray = self._read()
            panel = self._arena_panel(rgb, gray)
            if panel:
                return rgb, gray, panel
            self.on_progress(14, "点击主界面右下角【竞技】")
            if not self.ctx.tap_key("home_arena", "打开【竞技】面板"):
                self.result["clicked"]["arena"] = False
                return None
            self.result["clicked"]["arena"] = True
            got = self._wait_panel(4.0)
            if got:
                return got
            # 只有仍停在主页才允许再点一次竞技；若已变成别的前往界面，绝不盲点。
            rgb2, gray2 = self._read()
            at_home, _state, _score = self._is_home(rgb2, gray2)
            if not at_home:
                break
        return None

    def _locate_entry(self, panel, timeout=3.0):
        deadline = self.clock() + timeout
        rgb = gray = entry = None
        while True:
            rgb, gray = self._read()
            current = self._arena_panel(rgb, gray) or panel
            entry = find_creative_entry(rgb, current)
            if entry["score"] >= ENTRY_MIN_SCORE and entry["center"]:
                return rgb, gray, entry
            if self.clock() >= deadline:
                return rgb, gray, entry
            self.sleep(0.25)

    def _wait_cy_page(self, timeout=8.0):
        deadline = self.clock() + timeout
        while True:
            self.sleep(0.28)
            rgb, gray = self._read()
            anchor = find_cy_anchor(rgb)
            if anchor["score"] >= CY_ANCHOR_MIN_SCORE and anchor["center"]:
                return rgb, gray, anchor
            if self.clock() >= deadline:
                return None

    # ---------------------------------------------------------------- 退出

    def _leave_cy_page(self):
        """点识别到的右上角 ×，等待过场结束并连续两次确认稳定主页。"""
        outcome = {"attempted": True, "clicked": False, "clicks": [], "home_verified": False,
                   "anchor_gone": False}
        clicks = 0
        last_click_at = -99.0
        home_hits = 0
        deadline = self.clock() + 15.0
        rgb = gray = None
        while self.clock() < deadline:
            rgb, gray = self._read()
            anchor = find_cy_anchor(rgb)
            if anchor["score"] >= CY_ANCHOR_MIN_SCORE and anchor["center"]:
                home_hits = 0
                close = find_cy_close(rgb)
                can_click = clicks == 0 or (clicks < 2 and self.clock() - last_click_at >= 2.2)
                if can_click and close["score"] >= CY_CLOSE_MIN_SCORE and close["center"]:
                    cx, cy = close["center"]
                    self.log(f"  右上角 × 定位({cx:.0f},{cy:.0f})，模板分{close['score']:.3f}")
                    if self._tap(cx, cy, "创意庭院：右上角 × 返回主世界", check_guard=False):
                        clicks += 1
                        last_click_at = self.clock()
                        outcome.update(clicked=True, close_template=close["score"])
                        outcome["clicks"].append([float(cx), float(cy)])
                        self.result["clicked"]["cy_close"] = {"xy": [float(cx), float(cy)], "score": close["score"]}
                        self.sleep(0.65)
                        continue
                self.sleep(0.35)
                continue

            outcome["anchor_gone"] = True
            is_home, state, score = self._is_home(rgb, gray)
            if is_home:
                home_hits += 1
                if home_hits >= 2:
                    outcome.update(home_verified=True, state=state, home_score=round(score, 3),
                                   gray_mean=round(float(gray.mean()), 1))
                    self.result["home_verified"] = True
                    self._evidence("home_after")
                    self.log(f"  已回到稳定主页（入口匹配{score:.3f}，亮度均值{float(gray.mean()):.1f}）",
                             level="success")
                    break
                self.sleep(0.22)
                continue
            home_hits = 0
            # 过场/加载变暗期间只读等待，不按返回键、不重复点击。
            self.sleep(0.32)

        if not outcome["home_verified"]:
            if rgb is None or gray is None:
                rgb, gray = self._read()
            is_home, state, score = self._is_home(rgb, gray)
            outcome.update(home_verified=False, anchor_gone=find_cy_anchor(rgb)["score"] < CY_ANCHOR_MIN_SCORE,
                           state=state, home_score=round(score, 3), gray_mean=round(float(gray.mean()), 1))
            self.result["home_verified"] = False
            self._evidence("home_unverified")
            self.log(f"  ⚠ 创意庭院流程结束但未确认稳定主页（{state}, 分{score:.3f}, 均值{float(gray.mean()):.1f}）；"
                     "不盲按返回键", level="warning")
        self.result["screen_cleanup"] = outcome
        return outcome

    # ---------------------------------------------------------------- 主流程

    def _fail(self, message, verification):
        self.result.update(status="failed", verification=verification, error=message)
        self.log("  ⚠ " + message, level="warning")
        # 已进创意庭院则用识别到的 × 退出；只在还停在竞技面板时用已标定空白点收起。
        try:
            rgb, gray = self._read()
            if find_cy_anchor(rgb)["score"] >= CY_ANCHOR_MIN_SCORE:
                if not self.result.get("screen_cleanup"):
                    self._leave_cy_page()
            elif not self.result.get("screen_cleanup"):
                panel = self._arena_panel(rgb, gray)
                if panel:
                    self.ctx.tap_key("empty_spot", "收起【竞技】面板")
                    self.result["screen_cleanup"] = {"arena_closed_by_empty_spot": True}
        except Exception as exc:
            self.log(f"收尾提示（不覆盖主错误）：{exc}", level="warning")
        try:
            self._evidence("failed")
        except Exception:
            pass
        raise CourtyardError(message, result=self.result)

    def run(self) -> dict:
        ctx = self.ctx
        try:
            self.on_progress(5, "确认稳定游戏主页")
            rgb = gray = None
            deadline = self.clock() + 3.0
            while True:
                rgb, gray = self._read()
                is_home, state, score = self._is_home(rgb, gray)
                if is_home:
                    break
                if self.clock() >= deadline:
                    self.result["precondition"] = {"state": state, "home_score": round(score, 3),
                                                   "gray_mean": round(float(gray.mean()), 1)}
                    self._evidence("precondition_not_home")
                    self._fail(f"需要稳定游戏主页才开始创意庭院签到，当前识别为{state}（入口匹配{score:.3f}）；未点击任何按钮",
                               "precondition_failed")
                self.sleep(0.25)
            self.result["entry"]["home_score"] = round(score, 3)
            self._evidence("home_before")

            self.on_progress(12, "打开【竞技】面板")
            got = self._open_arena()
            if not got:
                self._evidence("arena_not_open")
                self._fail("竞技面板未打开：未能从弹窗矩形识别竞技界面，未盲点创意庭院入口", "arena_not_open")
            rgb, gray, panel = got
            self.result["arena_panel"] = panel
            self.log("  竞技面板已打开（使用弹窗矩形范围，不写死入口位置）")

            self.on_progress(24, "在竞技矩形框内实时定位【创意庭院】")
            rgb, gray, entry = self._locate_entry(panel)
            if entry["score"] < ENTRY_MIN_SCORE or not entry["center"]:
                self.result["entry"]["creative_entry"] = entry
                self._evidence("entry_not_found")
                self._fail(f"竞技面板已打开，但矩形框内未可靠识别【创意庭院】标识（score={entry['score']:.3f}）；未点击", "entry_not_found")
            self.result["entry"]["creative_entry"] = entry
            cx, cy = entry["center"]
            self.log(f"  【创意庭院】定位：模板分{entry['score']:.3f}，中心({cx:.0f},{cy:.0f})，"
                     f"矩形框({entry['panel']['x0']},{entry['panel']['y0']})-({entry['panel']['x1']},{entry['panel']['y1']})")
            self.on_progress(30, "点击已定位的【创意庭院】入口")
            if not self._tap(cx, cy, "【创意庭院】入口（竞技矩形框内实时定位）"):
                self._fail("创意庭院入口点击被安全守卫拒绝或未发出", "entry_click_not_sent")
            self.result["clicked"]["entry"] = {"xy": [cx, cy], "score": entry["score"]}

            self.on_progress(38, "等待进入【创作关卡】")
            got = self._wait_cy_page(8.0)
            if not got:
                # 点击可能被动画/弹窗吃掉：仅当仍在同一竞技面板且入口仍被定位时重试一次。
                rgb2, gray2 = self._read()
                still_panel = self._arena_panel(rgb2, gray2)
                retry_entry = find_creative_entry(rgb2, still_panel) if still_panel else None
                if still_panel and retry_entry and retry_entry["score"] >= ENTRY_MIN_SCORE and retry_entry["center"]:
                    self.log("  （重试一次）仍在竞技面板，重新点击实时定位到的【创意庭院】")
                    rx, ry = retry_entry["center"]
                    if self._tap(rx, ry, "【创意庭院】入口（重试，实时定位）"):
                        got = self._wait_cy_page(6.0)
            if not got:
                self._evidence("courtyard_not_open")
                self._fail("已点【创意庭院】入口，但未能进入【创作关卡】页；已保留截图", "courtyard_not_open")
            rgb, gray, anchor = got
            self.result["entry"]["cy_anchor"] = anchor
            self.log(f"  已进入【创作关卡】页（标题锚点分{anchor['score']:.3f}）")

            self.on_progress(46, "核对底部游玩币与创作币数量")
            final = last_read = None
            last_pair = None
            deadline = self.clock() + 4.0
            while self.clock() < deadline:
                rgb, gray = self._read()
                if find_cy_anchor(rgb)["score"] < CY_ANCHOR_MIN_SCORE:
                    self.sleep(0.25)
                    continue
                readings = read_currencies(rgb)
                last_read = readings
                if currencies_ok(readings):
                    pair = (readings["play"]["value"], readings["create"]["value"])
                    if pair == last_pair:
                        final = readings
                        break
                    last_pair = pair
                else:
                    last_pair = None
                self.sleep(0.26)
            if final is None:
                final = last_read or self.result["currencies"]
            self.result["currencies"] = final
            if not currencies_ok(final):
                bad = []
                for key, label in (("play", "游玩币"), ("create", "创作币")):
                    reading = final.get(key) or {}
                    bad.append(f"{label}({reading.get('digits') or '未读到'})")
                self._evidence("currencies_unreadable")
                self.log("  ⚠ 未能可靠读取两种货币数量：" + "、".join(bad), level="warning")
                self.on_progress(85, "货币未读清，识别右上角×并返回")
                self._leave_cy_page()
                self._fail("创意庭院已进入，但未能可靠读取游玩币/创作币；已保留截图并尝试关闭返回；未做其它点击",
                           "currency_unreadable")
            play = final["play"]["value"]
            create = final["create"]["value"]
            self.result["currency_snapshot"] = {
                "play": {"name": "游玩币", "value": play, "digits": final["play"]["digits"],
                         "confidence": final["play"].get("confidence"), "boxes": final["play"].get("boxes")},
                "create": {"name": "创作币", "value": create, "digits": final["create"]["digits"],
                           "confidence": final["create"].get("confidence"), "boxes": final["create"].get("boxes")},
            }
            self.on_progress(70, f"已读取 游玩币 {play} / 创作币 {create}")
            self.log(f"  ✅ 游玩币 {play}，创作币 {create}（两种货币画面稳定读数一致）", level="success",
                     data=self.result["currency_snapshot"])
            self._evidence("currencies_read")

            self.on_progress(84, "识别右上角 × 并返回主世界")
            self._leave_cy_page()
            if self.result.get("home_verified"):
                self.result.update(status="verified", verification="currencies_read_home_verified")
                self.log(f"  ✅ 创意庭院签到完成：游玩币 {play}，创作币 {create}；已返回稳定主页",
                         level="success")
                self.on_progress(100, "创意庭院签到完成")
            else:
                self.result.update(status="read_ok_home_unverified", verification="currencies_read_home_unverified")
                self.log("  ⚠ 两种货币已读取，但未确认回到稳定主页；请查看最后留证", level="warning")
                self.on_progress(100, "已读取货币，回主页待确认")
            return self.result
        except CourtyardError:
            raise
        except Exception as exc:
            self.result.update(status="failed", verification="error", error=str(exc))
            try:
                self._evidence("error")
            except Exception:
                pass
            raise CourtyardError(f"创意庭院执行异常：{exc}", result=self.result) from exc
