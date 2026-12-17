from __future__ import annotations

import json
import os
import shutil
import types
import unittest
import uuid
from datetime import datetime

import numpy as np

from pvz2.app import AppService
from pvz2.framework.runtime import TaskRuntime
from pvz2.framework.store import Store
from pvz2.signin.engine import SigninController, SigninError
from pvz2.signin.vision import analyze_calendar, red_badge
from pvz2.vision import Matcher, load_rgb, rgb_to_gray

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REF = os.path.join(ROOT, "refs")


class SigninVisionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        cls.matcher = Matcher(os.path.join(ROOT, "assets", "templates"), cfg["templates"])
        cls.home = load_rgb(os.path.join(REF, "signin", "home_20261217_unsigned_reference.png"))
        cls.signed = load_rgb(os.path.join(REF, "signin_panel.png"))
        cls.signed_old = load_rgb(os.path.join(REF, "r7_final.png"))

    def unsigned_variant(self):
        rgb = self.signed.copy()
        # 仅把今日框内的纯绿完成勾抹成奶油底色；保留其它历史日期的勾和高亮框。
        cal = analyze_calendar(rgb)
        mark, frame = cal["mark"], cal["frame"]
        self.assertIsNotNone(mark)
        y0, y1, x0, x1 = mark["y0"] - 1, mark["y1"] + 2, mark["x0"] - 1, mark["x1"] + 2
        rgb[y0:y1, x0:x1] = (239, 220, 169)
        return rgb

    def test_real_home_yes_badge_and_old_signed_no_badge(self):
        score, center = self.matcher.match(rgb_to_gray(self.home), "home_signin")
        self.assertGreater(score, 0.72)
        self.assertTrue(295 <= center[0] <= 312 and 145 <= center[1] <= 166)
        self.assertTrue(red_badge(self.home)["present"])
        self.assertGreater(red_badge(self.home)["red_pixels"], 300)
        self.assertFalse(red_badge(self.signed_old)["present"], "旧已签主页无提醒红点")
        self.assertEqual(red_badge(self.signed)["red_pixels"], 0)

    def test_real_signed_calendar_frame_and_green_check(self):
        cal = analyze_calendar(self.signed)
        self.assertTrue(cal["calendar"])
        self.assertTrue(cal["today_checked"])
        self.assertEqual((cal["frame"]["width"], cal["frame"]["height"]), (291, 248))
        self.assertEqual(cal["frame"]["cx"], 528.0)
        self.assertEqual(cal["frame"]["cy"], 498.5)
        self.assertTrue(cal["frame"]["x0"] < cal["mark"]["x0"] < cal["mark"]["x1"] < cal["frame"]["x1"])

    def test_remove_today_mark_still_finds_frame_but_unclaimed(self):
        cal = analyze_calendar(self.unsigned_variant())
        self.assertTrue(cal["calendar"])
        self.assertFalse(cal["today_checked"])
        self.assertIsNone(cal["mark"])
        self.assertEqual(cal["frame"]["width"], 291)

    def test_real_20261217_reward_frame_entry_auto_claimed_and_new_height(self):
        """真实12月主题：点入口即发奖；今日框移到底部高亮列且高度变为222，仍须识别。"""
        actual = load_rgb(os.path.join(REF, "signin", "verified_20261217_reward.png"))
        cal = analyze_calendar(actual)
        self.assertTrue(cal["calendar"])
        self.assertTrue(cal["today_checked"])
        self.assertEqual((cal["frame"]["x0"], cal["frame"]["y0"], cal["frame"]["width"], cal["frame"]["height"]),
                         (1247, 216, 291, 222))
        self.assertEqual((cal["frame"]["cx"], cal["frame"]["cy"]), (1392.0, 326.5))
        self.assertEqual((cal["mark"]["width"], cal["mark"]["height"]), (107, 79))
        home_after = load_rgb(os.path.join(REF, "signin", "home_20261217_signed_after.png"))
        self.assertFalse(red_badge(home_after)["present"])
        before = load_rgb(os.path.join(REF, "signin", "home_20261217_unsigned_reference.png"))
        self.assertTrue(red_badge(before)["present"])


class FakeCtx:
    def __init__(self, matcher, frames):
        self.matcher = matcher
        self.frames = frames
        self.phase = "home"
        self.rgb_current = frames[self.phase]()
        self.taps = []
        self.saved = []
        self.on_tap = lambda x, y: None
        self.close_controls_fn = lambda: []

    def frame(self, force=False):
        self.rgb_current = self.frames[self.phase]()
        return rgb_to_gray(self.rgb_current)

    def rgb(self):
        return self.rgb_current

    def save_shot(self, tag):
        self.saved.append(tag)
        return tag + ".png"

    def tap_xy(self, x, y, why):
        self.taps.append((x, y, why))
        self.on_tap(x, y)
        return True

    def close_controls(self):
        return self.close_controls_fn()


class SigninControllerOfflineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        cls.matcher = Matcher(os.path.join(ROOT, "assets", "templates"), cfg["templates"])
        cls.home = load_rgb(os.path.join(REF, "signin", "home_20261217_unsigned_reference.png"))
        cls.signed = load_rgb(os.path.join(REF, "signin_panel.png"))
        cls.signed_old = load_rgb(os.path.join(REF, "r7_final.png"))

    def unsigned(self):
        return SigninVisionTest.unsigned_variant(self)

    def make_ctx(self, home=None):
        frames = {"home": lambda: home if home is not None else self.home, "signed": lambda: self.signed}
        return FakeCtx(self.matcher, frames)

    def controller(self, ctx, timeout=0.2):
        return SigninController(ctx, log=lambda m: None, sleep=lambda _: None, observe_timeout=timeout)

    def test_entry_click_itself_auto_claims_and_check_visible(self):
        ctx = self.make_ctx()
        ctx.on_tap = lambda x, y: setattr(ctx, "phase", "signed")
        out = self.controller(ctx).run()
        self.assertEqual(out["status"], "verified")
        self.assertTrue(out["claimed"])
        self.assertEqual(out["method"], "entry_auto_claimed_check_visible")
        self.assertEqual(len(ctx.taps), 1, "入口打开后直接出现绿勾，不再点格子或其它按钮")
        self.assertTrue(any(x.endswith("home_before.png") for x in out["evidence"]))

    def test_already_signed_without_badge_is_already_verified_not_claimed(self):
        ctx = self.make_ctx(home=self.signed_old)
        ctx.on_tap = lambda x, y: setattr(ctx, "phase", "signed")
        out = self.controller(ctx).run()
        self.assertEqual(out["status"], "already_verified")
        self.assertFalse(out["claimed"])
        self.assertEqual(len(ctx.taps), 1, "只打开月历，绿勾存在不领奖不点格")

    def test_unsigned_frame_click_center_position_independent_then_check(self):
        unsigned = self.unsigned()
        ctx = self.make_ctx()
        ctx.frames["unsigned"] = lambda: unsigned
        ctx.on_tap = lambda x, y: setattr(ctx, "phase", "unsigned" if ctx.phase == "home" else "signed")
        out = self.controller(ctx).run()
        self.assertEqual(out["status"], "verified")
        self.assertTrue(out["claimed"])
        self.assertEqual(out["method"], "today_frame_click_then_check_visible")
        self.assertEqual(len(ctx.taps), 2)
        self.assertEqual(ctx.taps[1][:2], (528.0, 498.5))
        self.assertIn("今日高亮框", ctx.taps[1][2])
        self.assertEqual(out["unknown_overlay_evidence"] if "unknown_overlay_evidence" in out else None, None)

    def test_reward_overlay_only_gold_close_x_then_check(self):
        unsigned = self.unsigned()
        overlay = np.full((1080, 1920, 3), 55, dtype=np.uint8)
        control = types.SimpleNamespace(x=1613.0, y=73.0)
        ctx = self.make_ctx()
        ctx.frames.update({"unsigned": lambda: unsigned, "overlay": lambda: overlay})

        def tapped(x, y):
            if ctx.phase == "home":
                ctx.phase = "unsigned"
            elif ctx.phase == "unsigned":
                ctx.phase = "overlay"
            elif ctx.phase == "overlay":
                self.assertEqual((x, y), (1613.0, 73.0))
                ctx.phase = "signed"

        ctx.on_tap = tapped
        ctx.close_controls_fn = lambda: [control] if ctx.phase == "overlay" else []
        out = self.controller(ctx).run()
        self.assertEqual(out["status"], "verified")
        self.assertEqual(out["dismissals"], 1)
        self.assertEqual(len(ctx.taps), 3)
        self.assertIn("通用暖金", ctx.taps[2][2])

    def test_unknown_overlay_without_safe_control_stops_without_blind_click(self):
        unsigned = self.unsigned()
        overlay = np.full((1080, 1920, 3), 55, dtype=np.uint8)
        ctx = self.make_ctx()
        ctx.frames.update({"unsigned": lambda: unsigned, "overlay": lambda: overlay})
        ctx.on_tap = lambda x, y: setattr(ctx, "phase", "unsigned" if ctx.phase == "home" else "overlay")
        out = self.controller(ctx, timeout=1.0).run()
        self.assertEqual(out["status"], "uncertain")
        self.assertTrue(out["action_sent"])
        self.assertFalse(out["claimed"])
        self.assertEqual(out["verification"], "action_sent_but_unknown_overlay")
        self.assertEqual(len(ctx.taps), 2, "入口+今日格；绝不在未知奖励层猜点领取/购买/广告")
        self.assertTrue(any(x.endswith("unknown_overlay_no_safe_action.png") for x in out["evidence"]))

    def test_entry_auto_popup_then_gold_x_back_to_marked_calendar(self):
        overlay = np.full((1080, 1920, 3), 55, dtype=np.uint8)
        control = types.SimpleNamespace(x=1613.0, y=73.0)
        ctx = self.make_ctx()
        ctx.frames.update({"overlay": lambda: overlay})
        ctx.on_tap = lambda x, y: setattr(ctx, "phase", "overlay" if ctx.phase == "home" else "signed")
        ctx.close_controls_fn = lambda: [control] if ctx.phase == "overlay" else []
        out = self.controller(ctx).run()
        self.assertEqual(out["status"], "verified")
        self.assertEqual(out["method"], "entry_auto_claimed_check_visible")
        self.assertEqual(len(ctx.taps), 2)

    def test_not_home_never_clicks(self):
        ctx = self.make_ctx()
        ctx.phase = "signed"
        ctrl = self.controller(ctx)
        with self.assertRaises(SigninError) as got:
            ctrl.run()
        self.assertEqual(ctx.taps, [])
        self.assertEqual(got.exception.result["status"], "failed")


class SigninPersistenceTest(unittest.TestCase):
    def setUp(self):
        tmp = os.path.join(os.path.dirname(__file__), ".tmp")
        os.makedirs(tmp, exist_ok=True)
        self.db = os.path.join(tmp, "signin-" + uuid.uuid4().hex + ".db")
        self.store = Store(self.db)

    def tearDown(self):
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(self.db + suffix)
            except OSError:
                pass

    def test_same_day_guard_only_for_verified_or_ambiguous_action(self):
        day = "2026-12-18"
        self.store.start_signin_run("t1", day)
        self.assertFalse(self.store.signin_done_today(day), "running不加锁，失败前可重试")
        self.store.update_signin_run("t1", status="failed", claimed=0, verification="precondition_failed", data={"attempts": 1})
        self.assertFalse(self.store.signin_done_today(day))
        self.store.start_signin_run("t2", day)
        self.store.update_signin_run("t2", status="verified", claimed=1, verification="calendar_green_check", data={"evidence": ["a.png"]})
        self.assertTrue(self.store.signin_done_today(day))
        self.assertFalse(self.store.signin_done_today("2026-12-19"))
        run = self.store.latest_signin_run()
        self.assertEqual((run["task_id"], run["status"], run["claimed"], run["verification"]), ("t2", "verified", True, "calendar_green_check"))
        self.assertEqual(run["data"]["evidence"], ["a.png"])
        self.store.start_signin_run("t3", "2026-12-19")
        self.store.update_signin_run("t3", status="uncertain", claimed=0, verification="verification_timeout", data={})
        self.assertTrue(self.store.signin_done_today("2026-12-19"), "动作已发但未确认也锁当天，避免重复领取")

    def test_app_same_day_guard_returns_before_device_or_click(self):
        svc = AppService(db_path=self.db, start_worker=False, logger=lambda m: None)
        today = datetime.now().astimezone().date().isoformat()
        self.store.start_signin_run("earlier", today)
        self.store.update_signin_run("earlier", status="verified", claimed=True, verification="calendar_green_check", data={})
        task = self.store.create_task("signin", "run", {})
        rt = TaskRuntime(self.store, task, logger=lambda m: None)
        result = svc._run_signin(task, rt)
        self.assertEqual((result["status"], result["claimed"], result["skipped_reason"]), ("already_verified", False, "same_day_guard"))
        self.assertEqual(self.store.latest_signin_run()["task_id"], "earlier", "同日保护发生在 connect/创建新Run之前")
        events = self.store.list_events(task["id"])
        self.assertTrue(any("不点击任何按钮" in e["message"] for e in events))
        svc.close()


if __name__ == "__main__":
    unittest.main()
