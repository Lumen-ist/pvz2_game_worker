from __future__ import annotations

import os
import shutil
import tempfile
import types
import unittest
import uuid
from unittest import mock

import numpy as np

from pvz2.adventure.navigator import AdventureUI
from pvz2.app import AppService
from pvz2.errors import StepError
from pvz2.framework.runtime import TaskRuntime


class FakeClock:
    def __init__(self):
        self.now = 100.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class CloseContext:
    def __init__(self, *, opened=True, generic=True, template=True, accepts=True, home_ready=True):
        self.opened = opened
        self.generic = generic
        self.template = template
        self.accepts = accepts
        self.home_ready = home_ready
        self.taps = []
        self.saved = []
        self.logs = []
        self.threshold = 0.75
        self.matcher = self

    def frame(self, force=False):
        return np.full((4, 4), 105 if (self.home_ready and not self.opened) else 40, dtype=np.uint8)

    def match(self, gray, name):
        if name == "adv_anchor":
            return (0.99 if self.opened else 0.11, (949.0, 68.0))
        if name == "adv_close_x":
            return ((0.91, (1593.2, 134.1)) if self.template else (0.25, None))
        if name == "home_signin":
            return ((0.95, (303.0, 157.0)) if self.home_ready and not self.opened else (0.10, None))
        return (0.0, None)

    def close_controls(self):
        if self.opened and self.generic:
            return [types.SimpleNamespace(x=1593.3, y=134.4)]
        return []

    def tap_xy(self, x, y, why, check_guard=True):
        self.taps.append((x, y, why))
        if not self.accepts:
            return False
        if (x, y) in ((1593, 134), (1593, 134.4), (1593, 134.1)):
            self.opened = False
        return True

    def save_shot(self, tag):
        self.saved.append(tag)
        return tag + ".png"

    def log(self, msg):
        self.logs.append(msg)


class AdventureCloseAfterTaskTest(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.time_patch = mock.patch("pvz2.adventure.navigator.time", self.clock)
        self.time_patch.start()
        self.addCleanup(self.time_patch.stop)

    def test_not_on_adventure_panel_never_clicks_or_sends_back(self):
        ctx = CloseContext(opened=False, generic=False)
        out = AdventureUI(ctx).close_after_task()
        self.assertFalse(out["closed"])
        self.assertEqual(out["reason"], "adventure_panel_not_open")
        self.assertEqual(ctx.taps, [])
        self.assertEqual(ctx.saved, [])

    def test_open_panel_uses_only_generic_close_x_once_then_verifies_anchor_gone(self):
        ctx = CloseContext(opened=True, generic=True)
        out = AdventureUI(ctx).close_after_task()
        self.assertTrue(out["closed"])
        self.assertTrue(out["verified"])
        self.assertTrue(out["home_ready"])
        self.assertEqual(out["method"], "warm_gold_close_control")
        self.assertEqual(out["clicked"], [1593, 134])
        self.assertEqual(len(ctx.taps), 1)
        self.assertIn("收起面板", ctx.taps[0][2])
        self.assertEqual(ctx.saved, ["adv_task_finished_before_close", "adv_task_finished_closed_home_ready"])
        self.assertFalse(ctx.opened)

    def test_specific_adv_close_template_is_fallback_when_generic_control_missing(self):
        ctx = CloseContext(opened=True, generic=False, template=True)
        out = AdventureUI(ctx).close_after_task()
        self.assertTrue(out["closed"])
        self.assertEqual(out["method"], "adv_close_x_template")
        self.assertEqual(out["clicked"], [1593, 134])
        self.assertEqual(len(ctx.taps), 1)

    def test_no_recognized_close_control_no_blind_click(self):
        ctx = CloseContext(opened=True, generic=False, template=False)
        out = AdventureUI(ctx).close_after_task()
        self.assertFalse(out["closed"])
        self.assertEqual(out["reason"], "close_control_not_recognized")
        self.assertEqual(ctx.taps, [])

    def test_still_visible_after_one_click_reports_failure_without_second_tap(self):
        class NeverCloses(CloseContext):
            def tap_xy(self, x, y, why, check_guard=True):
                self.taps.append((x, y, why))
                return True

        ctx = NeverCloses(opened=True, generic=True)
        out = AdventureUI(ctx).close_after_task()
        self.assertFalse(out["closed"])
        self.assertEqual(out["reason"], "still_visible_after_close")
        self.assertEqual(len(ctx.taps), 1, "已尝试一次后仍可见，不得循环点击/改用返回键")
        self.assertIn("adv_task_close_not_verified", ctx.saved)

    def test_closed_but_still_loading_is_not_reported_as_stable_home(self):
        ctx = CloseContext(opened=True, generic=True, home_ready=False)
        out = AdventureUI(ctx).close_after_task()
        self.assertTrue(out["closed"])
        self.assertTrue(out["verified"])
        self.assertFalse(out["home_ready"])
        self.assertEqual(out["reason"], "closed_home_not_confirmed_stable")
        self.assertEqual(len(ctx.taps), 1, "已收起面板后只等待，不再点击其它控件")
        self.assertIn("adv_task_closed_home_not_stable", ctx.saved)


class AdventureTaskCleanupIntegrationTest(unittest.TestCase):
    def setUp(self):
        root = os.path.join(os.path.dirname(__file__), ".tmp")
        os.makedirs(root, exist_ok=True)
        self.run_dir = os.path.join(root, "cleanup-" + uuid.uuid4().hex)
        os.makedirs(self.run_dir, exist_ok=True)
        self.addCleanup(lambda: shutil.rmtree(self.run_dir, ignore_errors=True))
        self.db = os.path.join(self.run_dir, "test.db")
        self.svc = AppService(db_path=self.db, start_worker=False, logger=lambda m: None)
        self.addCleanup(self.svc.close)
        self.calls = []

        class FakeCtx:
            def ensure_device(self):
                self.calls.append("ensure_device")

        self.svc._make_ctx = lambda rt: types.SimpleNamespace(ensure_device=lambda: self.calls.append("ensure_device"))

        calls = self.calls

        class FakeUI:
            def __init__(self, ctx):
                calls.append("init_ui")

            def ensure_open(self):
                calls.append("ensure_open")
                return True

            def close_after_task(self):
                calls.append("close_after_task")
                return {"closed": True, "verified": True, "reason": "confirmed_left_adventure_panel",
                        "home_ready": True, "clicked": [1593, 134], "method": "warm_gold_close_control"}

        self.fake_ui = FakeUI

    def task_runtime(self, action, payload):
        task = self.svc.store.create_task("adventure", action, payload)
        return task, TaskRuntime(self.svc.store, task, logger=lambda m: None)

    def test_explore_success_closes_panel_and_returns_cleanup_evidence(self):
        task, rt = self.task_runtime("explore", {"item_ids": ["adv-001"]})

        def started(*args):
            self.calls.append("execute_one")
            return {"item_id": "adv-001", "status_after": "exploring"}

        with mock.patch("pvz2.app.AdventureUI", self.fake_ui), mock.patch("pvz2.app.execute_one", side_effect=started):
            result = self.svc._run_adventure_explore(task, rt)
        self.assertEqual(result["started"], ["adv-001"])
        self.assertTrue(result["screen_cleanup"]["closed"])
        self.assertEqual(self.calls, ["ensure_device", "init_ui", "ensure_open", "execute_one", "close_after_task"])
        self.assertEqual(self.svc.store.adventure_state_map()["adv-001"]["status"], "exploring")
        self.assertTrue(any("确认回到稳定主页" in e["message"] for e in self.svc.store.list_events(task["id"])))

    def test_explore_failure_still_runs_single_cleanup_without_overwriting_error(self):
        task, rt = self.task_runtime("explore", {"item_ids": ["adv-001"]})

        def failed(*args):
            self.calls.append("execute_one")
            raise StepError("模拟选卡确认失败")

        with mock.patch("pvz2.app.AdventureUI", self.fake_ui), mock.patch("pvz2.app.execute_one", side_effect=failed):
            with self.assertRaisesRegex(StepError, "模拟选卡确认失败"):
                self.svc._run_adventure_explore(task, rt)
        self.assertEqual(self.calls, ["ensure_device", "init_ui", "ensure_open", "execute_one", "close_after_task"])
        self.assertEqual(self.svc.store.adventure_state_map()["adv-001"]["status"], "available")

    def test_scan_success_includes_cleanup_result(self):
        task, rt = self.task_runtime("scan", {})
        fake_scan = types.SimpleNamespace(observations=[], warnings=[], pages=[])
        with mock.patch("pvz2.app.AdventureUI", self.fake_ui), mock.patch("pvz2.app.scan_all", return_value=fake_scan):
            result = self.svc._run_adventure_scan(task, rt)
        self.assertTrue(result["screen_cleanup"]["closed"])
        self.assertEqual(self.calls, ["ensure_device", "init_ui", "close_after_task"])


if __name__ == "__main__":
    unittest.main()
