from __future__ import annotations

import json
import os
import shutil
import types
import unittest
import uuid
from unittest import mock

import numpy as np

from pvz2.app import AppService
from pvz2.colorops import golden_pixels
from pvz2.friend_like import FriendLikeController, FriendLikeError
from pvz2.framework.runtime import TaskRuntime
from pvz2.states import classify
from pvz2.vision import Matcher, load_rgb, rgb_to_gray

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REF = os.path.join(ROOT, "refs", "friend_like")


class FriendLikeVisionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
            cls.cfg = json.load(f)
        cls.matcher = Matcher(os.path.join(ROOT, "assets", "templates"), cls.cfg["templates"])
        cls.home_before = load_rgb(os.path.join(REF, "20261217_home_before.png"))
        cls.daily = load_rgb(os.path.join(REF, "20261217_daily_open.png"))
        cls.liked_before = load_rgb(os.path.join(REF, "20261217_friend_before_like.png"))
        cls.liked_after = load_rgb(os.path.join(REF, "20261217_friend_after_like.png"))
        cls.home_after = load_rgb(os.path.join(REF, "20261217_home_after.png"))
        cls.box = {"x0": 1150, "y0": 960, "x1": 1470, "y1": 1050}

    def test_real_home_and_navigation_templates_after_roi_fix(self):
        for rgb in (self.home_before, self.home_after):
            gray = rgb_to_gray(rgb)
            state, score = classify(self.matcher, gray, 0.75, rgb=rgb)
            self.assertEqual(state, "home")
            self.assertGreater(score, 0.90)
            self.assertGreater(float(gray.mean()), 75)
        daily_friend, center = self.matcher.match(rgb_to_gray(self.daily), "daily_friend")
        self.assertGreater(daily_friend, 0.97, "日常好友实际位置在x≈1166，ROI必须覆盖")
        self.assertEqual((int(center[0]), int(center[1])), (1166, 807))
        anchor, _ = self.matcher.match(rgb_to_gray(self.daily), "daily_anchor")
        self.assertGreater(anchor, 0.75)

    def test_real_friend_button_gold_to_gray_while_gray_template_stays_similar(self):
        before_gray, after_gray = rgb_to_gray(self.liked_before), rgb_to_gray(self.liked_after)
        sb, cb = self.matcher.match(before_gray, "friend_like_btn")
        sa, ca = self.matcher.match(after_gray, "friend_like_btn")
        self.assertGreater(sb, 0.95)
        self.assertGreater(sa, 0.95, "灰度模板刻意不能区分两态")
        self.assertLess(abs(cb[0] - ca[0]) + abs(cb[1] - ca[1]), 2)
        before, after = golden_pixels(self.liked_before, self.box), golden_pixels(self.liked_after, self.box)
        self.assertGreater(before, 5000)
        self.assertLess(after, 500)
        for rgb in (self.liked_before, self.liked_after):
            score, _ = self.matcher.match(rgb_to_gray(rgb), "friend_anchor")
            self.assertGreater(score, 0.95)
            score, _ = self.matcher.match(rgb_to_gray(rgb), "friend_close_x")
            self.assertGreater(score, 0.95)


class FakeClock:
    def __init__(self):
        self.t = 0.0
        self.sleeps = []

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.t += seconds


class FakeFriendCtx:
    """用本次实机五张真实画面驱动状态机，不连接ADB。"""
    def __init__(self, matcher, frames, clock, start_friend="available", click_takes_effect=True):
        self.matcher = matcher
        self.threshold = 0.75
        self.frames = frames
        self.clock = clock
        self.phase = "home"
        self.current_rgb = None
        self.taps = []
        self.saved = []
        self.start_friend = start_friend
        self.click_takes_effect = click_takes_effect

    def frame(self, force=False):
        rgb = self.frames[self.phase]
        self.current_rgb = rgb
        return rgb_to_gray(rgb)

    def rgb(self):
        return self.current_rgb

    def save_shot(self, tag):
        self.saved.append(tag)
        return tag + ".png"

    def find(self, name):
        return self.matcher.match(self.frame(), name)

    def wait_for(self, name, timeout=4.0, interval=0.5):
        return self.find(name)[0] >= self.threshold

    def tap_key(self, key, why):
        self.taps.append(("key", key, why))
        if key == "home_daily":
            self.phase = "daily"
        return True

    def tap_template(self, name, why):
        score, center = self.find(name)
        if score < self.threshold:
            return False
        return self.tap_xy(center[0], center[1], why, check_guard=False)

    def tap_xy(self, x, y, why, check_guard=True):
        self.taps.append(("xy", round(float(x)), round(float(y)), why))
        if "日常 → 好友" in why:
            self.phase = "friend_available" if self.start_friend == "available" else "friend_liked"
        elif "【一键点赞】" in why:
            if self.click_takes_effect:
                self.phase = "friend_liked"
        elif "关闭好友面板" in why:
            self.phase = "home_after"
        return True


class FriendLikeControllerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
            cls.cfg = json.load(f)
        cls.matcher = Matcher(os.path.join(ROOT, "assets", "templates"), cls.cfg["templates"])
        cls.frames = {
            "home": load_rgb(os.path.join(REF, "20261217_home_before.png")),
            "daily": load_rgb(os.path.join(REF, "20261217_daily_open.png")),
            "friend_available": load_rgb(os.path.join(REF, "20261217_friend_before_like.png")),
            "friend_liked": load_rgb(os.path.join(REF, "20261217_friend_after_like.png")),
            "home_after": load_rgb(os.path.join(REF, "20261217_home_after.png")),
        }

    def make(self, **kwargs):
        clock = FakeClock()
        ctx = FakeFriendCtx(self.matcher, self.frames, clock, **kwargs)
        logs = []
        return ctx, clock, logs, FriendLikeController(ctx, log=lambda m, **k: logs.append(str(m)), sleep=clock.sleep, clock=clock.now)

    def test_available_clicks_once_verifies_gray_then_returns_verified_home(self):
        ctx, clock, logs, ctl = self.make()
        result = ctl.run()
        self.assertEqual(result["status"], "verified_liked")
        self.assertEqual(result["verification"], "button_gold_to_gray")
        self.assertTrue(result["like_clicked"] and result["liked_confirmed"] and result["home_verified"])
        self.assertGreater(result["verification_data"]["gold_before"], 5000)
        self.assertEqual(result["verification_data"]["gold_after"], 0)
        xy_taps = [t for t in ctx.taps if t[0] == "xy"]
        self.assertEqual(len(xy_taps), 3, "日常→好友、仅一次一键点赞、关闭好友面板")
        self.assertEqual((xy_taps[0][1:3], xy_taps[1][1:3], xy_taps[2][1:3]), ((1166, 807), (1310, 1008), (1569, 137)))
        self.assertEqual(sum(1 for t in xy_taps if "一键点赞" in t[3]), 1)
        for tag in ("friend_like_03_before_like", "friend_like_04_after_like", "friend_like_05_home_after"):
            self.assertIn(tag, ctx.saved)
        self.assertIn("已回到稳定主页", "\n".join(logs))

    def test_already_gray_never_clicks_like_and_still_returns_home(self):
        ctx, clock, logs, ctl = self.make(start_friend="already")
        result = ctl.run()
        self.assertEqual(result["status"], "already_liked")
        self.assertEqual(result["verification"], "button_gray_already_liked")
        self.assertTrue(result["liked_confirmed"] and result["home_verified"])
        self.assertFalse(result["like_clicked"])
        xy_taps = [t for t in ctx.taps if t[0] == "xy"]
        self.assertFalse(any("一键点赞" in t[3] for t in xy_taps), "灰色按钮绝不能重复点")
        self.assertEqual((xy_taps[0][1:3], xy_taps[-1][1:3]), ((1166, 807), (1569, 137)))

    def test_click_without_gray_confirmation_is_single_attempt_and_cleans_up(self):
        ctx, clock, logs, ctl = self.make(click_takes_effect=False)
        with self.assertRaises(FriendLikeError) as cm:
            ctl.run()
        result = cm.exception.result
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["verification"], "click_sent_unconfirmed")
        self.assertTrue(result["like_clicked"] and result["home_verified"])
        xy_taps = [t for t in ctx.taps if t[0] == "xy"]
        self.assertEqual(sum(1 for t in xy_taps if "一键点赞" in t[3]), 1, "未确认时不重复点")
        self.assertEqual(xy_taps[-1][3], "关闭好友面板")
        self.assertIn("不重复点击", str(cm.exception))

    def test_precondition_not_home_fails_without_any_click(self):
        ctx, clock, logs, ctl = self.make()
        ctx.phase = "friend_liked"
        ctx.frames = dict(self.frames)
        # 起始已是好友面板：必须拒绝，不能把它当主页点底部坐标。
        with self.assertRaises(FriendLikeError):
            ctl.run()
        # _fail 的 evidence 读取帧，phase仍是好友；但未点过主页入口 -> taps没有。
        self.assertFalse(any(t[0] in ("key", "xy") for t in ctx.taps))


class FriendLikeServiceTest(unittest.TestCase):
    def setUp(self):
        base = os.path.join(os.path.dirname(__file__), ".tmp")
        os.makedirs(base, exist_ok=True)
        self.root = os.path.join(base, "friend-like-" + uuid.uuid4().hex)
        os.makedirs(self.root)
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))
        self.svc = AppService(db_path=os.path.join(self.root, "t.db"), start_worker=False, logger=lambda m: None)
        self.addCleanup(self.svc.close)
        self.store = self.svc.store
        self.home_gray = np.full((108, 192), 100.0, dtype=np.float32)
        self.home_rgb = np.zeros((108, 192, 3), dtype=np.uint8)
        self.svc._make_ctx = lambda rt: types.SimpleNamespace(
            ensure_device=lambda: None, frame=lambda force=False: self.home_gray, rgb=lambda: self.home_rgb,
            matcher=None, threshold=0.75)

    def _task_rt(self):
        task = self.store.create_task("friend_like", "run", {})
        return task, TaskRuntime(self.store, task, logger=lambda m: None)

    def _run_with(self, result=None, exc=None):
        class Stub:
            calls = 0
            def __init__(self, ctx, log=None, on_progress=None):
                type(self).calls += 1
                self.result = dict(result or {})
            def run(self):
                if exc is not None:
                    raise exc
                return self.result
        task, rt = self._task_rt()
        with mock.patch("pvz2.states.classify", return_value=("home", 0.95)), mock.patch("pvz2.friend_like.FriendLikeController", Stub):
            try:
                got = self.svc._run_friend_like(task, rt)
                return got, None, Stub
            except Exception as error:
                return None, error, Stub

    def test_verified_run_persists_and_same_day_second_task_skips_without_device(self):
        result = {"status": "verified_liked", "verification": "button_gold_to_gray", "like_clicked": True,
                  "liked_confirmed": True, "home_verified": True, "evidence": ["a.png", "b.png"]}
        got, error, Stub = self._run_with(result=result)
        self.assertIsNone(error)
        self.assertEqual(Stub.calls, 1)
        self.assertEqual(got["status"], "verified_liked")
        latest = self.store.latest_friend_like_run()
        self.assertEqual((latest["status"], latest["liked"], latest["verification"], latest["finished_at"] is not None),
                         ("verified_liked", True, "button_gold_to_gray", True))
        self.assertTrue(self.store.friend_like_done_today(latest["local_date"]))
        # 第二次直接同日守卫返回，不构造ctx/不操作设备。
        self.svc._make_ctx = lambda rt: (_ for _ in ()).throw(AssertionError("同日守卫不应连接设备"))
        task, rt = self._task_rt()
        second = self.svc._run_friend_like(task, rt)
        self.assertEqual(second["status"], "already_verified")
        self.assertEqual(second["skipped_reason"], "same_day_guard")
        self.assertEqual(len(self.store.list_friend_like_runs()), 1)
        ov = self.svc.overview()
        self.assertTrue(ov["friend_like"]["today_done"])
        self.assertEqual(ov["friend_like"]["latest_run"]["status"], "verified_liked")
        feat = next(f for f in ov["features"] if f["id"] == "friend_like")
        self.assertEqual((feat["status"], [a["id"] for a in feat["actions"]]), ("ready", ["run"]))

    def test_already_liked_persists_done_without_claiming_this_run_liked(self):
        result = {"status": "already_liked", "verification": "button_gray_already_liked", "like_clicked": False,
                  "liked_confirmed": True, "home_verified": True, "evidence": []}
        got, error, _ = self._run_with(result=result)
        self.assertIsNone(error)
        latest = self.store.latest_friend_like_run()
        self.assertEqual((latest["status"], latest["liked"], latest["verification"]),
                         ("already_liked", False, "button_gray_already_liked"))
        self.assertTrue(self.store.friend_like_done_today(latest["local_date"]))

    def test_unconfirmed_click_is_uncertain_and_locks_same_day_but_precondition_failure_can_retry(self):
        failed = FriendLikeError("已点击但没变灰", result={"status": "failed", "verification": "click_sent_unconfirmed",
                                                          "like_clicked": True, "liked_confirmed": False, "home_verified": True})
        _, error, _ = self._run_with(exc=failed)
        self.assertIsInstance(error, FriendLikeError)
        latest = self.store.latest_friend_like_run()
        self.assertEqual((latest["status"], latest["liked"], latest["verification"], latest["data"]["like_clicked"]),
                         ("uncertain", False, "click_sent_unconfirmed", True))
        self.assertTrue(self.store.friend_like_done_today(latest["local_date"]))

        # 新的一天（清空临时库账本）模拟前置失败：未点击任何点赞按钮，应允许重试。
        with self.store._conn() as c:
            c.execute("DELETE FROM friend_like_runs")
        pre = FriendLikeError("需要稳定主页", result={"status": "failed", "verification": "failed", "like_clicked": False,
                                                       "liked_confirmed": False, "home_verified": False})
        _, error, _ = self._run_with(exc=pre)
        self.assertIsInstance(error, FriendLikeError)
        latest = self.store.latest_friend_like_run()
        self.assertEqual((latest["status"], latest["liked"]), ("failed", False))
        self.assertFalse(self.store.friend_like_done_today(latest["local_date"]))

    def test_not_home_auto_calls_verified_open_game_then_runs_controller(self):
        order = []
        class FakeOpenGame:
            def __init__(self, ctx):
                self.ctx = ctx
            def run(self):
                order.append("open_game")
                return True
        class StubController:
            def __init__(self, ctx, log=None, on_progress=None):
                self.result = {"status": "already_liked", "verification": "button_gray_already_liked",
                               "like_clicked": False, "liked_confirmed": True, "home_verified": True, "evidence": []}
            def run(self):
                order.append("controller")
                return self.result
        task, rt = self._task_rt()
        with mock.patch("pvz2.states.classify", return_value=("unknown", 0.0)), \
                mock.patch("pvz2.modules.open_game.OpenGame", FakeOpenGame), \
                mock.patch("pvz2.friend_like.FriendLikeController", StubController):
            got = self.svc._run_friend_like(task, rt)
        self.assertEqual(got["status"], "already_liked")
        self.assertEqual(order, ["open_game", "controller"], "MuMu在安卓桌面时先复用OpenGame，再执行好友流程")


if __name__ == "__main__":
    unittest.main()
