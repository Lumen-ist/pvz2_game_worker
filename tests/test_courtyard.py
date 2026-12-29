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
from pvz2.courtyard import CourtyardController, CourtyardError
from pvz2.courtyard.vision import (detect_arena_panel, find_creative_entry,
                                    find_cy_anchor, find_cy_close, read_currencies)
from pvz2.framework.runtime import TaskRuntime
from pvz2.vision import Matcher, load_rgb, rgb_to_gray

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8-sig"))


def _img(rel):
    return load_rgb(os.path.join(ROOT, rel))


class CourtyardVisionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.arena = _img("refs/arena_panel.png")
        cls.cy_1920 = _img("refs/cy_panel.png")
        cls.cy_1909 = _img("tests/fixtures/courtyard_1909.png")
        cls.home = _img("refs/signin/home_20261217_unsigned_reference.png")

    def test_currency_reader_matches_both_real_screenshots(self):
        for rgb, expected in ((self.cy_1920, (0, 180)), (self.cy_1909, (12, 156))):
            got = read_currencies(rgb)
            self.assertEqual((got["play"]["value"], got["create"]["value"]), expected)
            self.assertEqual((got["play"]["digits"], got["create"]["digits"]),
                             (str(expected[0]), str(expected[1])))
            self.assertGreaterEqual(got["play"]["confidence"], 0.60)
            self.assertGreaterEqual(got["create"]["confidence"], 0.60)

    def test_entry_found_inside_arena_rectangle_and_moved_layout(self):
        original = find_creative_entry(self.arena)
        self.assertGreaterEqual(original["score"], 0.95)
        self.assertIsNotNone(original["center"])
        panel = original["panel"]
        self.assertTrue(panel["x0"] < original["center"][0] < panel["x1"])
        self.assertTrue(panel["y0"] < original["center"][1] < panel["y1"])

        moved = self.arena.copy()
        patch = moved[730:905, 1000:1280].copy()
        moved[580:900, 835:1655] = [66, 65, 99]
        moved[600:775, 880:1160] = patch
        panel2 = detect_arena_panel(moved)
        entry2 = find_creative_entry(moved, panel2)
        self.assertGreaterEqual(entry2["score"], 0.95)
        self.assertAlmostEqual(entry2["center"][0], original["center"][0] - 120, delta=4)
        self.assertAlmostEqual(entry2["center"][1], original["center"][1] - 130, delta=4)
        self.assertTrue(panel2["x0"] < entry2["center"][0] < panel2["x1"])
        self.assertTrue(panel2["y0"] < entry2["center"][1] < panel2["y1"])

    def test_anchor_and_close_x_are_recognized_on_courtyard_page(self):
        for rgb in (self.cy_1920, self.cy_1909):
            anchor = find_cy_anchor(rgb)
            close = find_cy_close(rgb)
            self.assertGreaterEqual(anchor["score"], 0.90)
            self.assertGreaterEqual(close["score"], 0.90)
            self.assertTrue(anchor["center"][0] < close["center"][0])


class FakeGameCtx:
    """真实截图 + 只接收识别坐标的假点击；点错坐标不会改状态。"""

    def __init__(self, frames, cfg):
        self.frames = frames
        self.cfg = cfg
        self.matcher = Matcher(os.path.join(ROOT, "assets", "templates"), cfg["templates"])
        self.threshold = cfg["thresholds"]["match"]
        self.coords = cfg["coords"]
        self.phase = "home"
        self.tap_keys = []
        self.taps = []
        self.evidence = []

    def frame(self, force=False):
        return rgb_to_gray(self.rgb())

    def rgb(self):
        return self.frames[self.phase]

    def save_shot(self, tag):
        self.evidence.append(tag)
        return f"fake/{tag}.png"

    def tap_key(self, key, why):
        self.tap_keys.append(key)
        if key == "home_arena" and self.phase == "home":
            self.phase = "arena"
            return True
        if key == "empty_spot" and self.phase == "arena":
            self.phase = "home"
            return True
        return False

    def tap_xy(self, x, y, why, check_guard=True):
        self.taps.append((round(x), round(y), why))
        if self.phase == "arena":
            entry = find_creative_entry(self.frames["arena"])
            cx, cy = entry["center"]
            if abs(x - cx) <= 3 and abs(y - cy) <= 3:
                self.phase = "cy"
                return True
        elif self.phase == "cy":
            close = find_cy_close(self.frames["cy"])
            cx, cy = close["center"]
            if abs(x - cx) <= 3 and abs(y - cy) <= 3:
                self.phase = "home"
                return True
        return False


class CourtyardControllerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        home = load_rgb(os.path.join(ROOT, "refs/signin/home_20261217_unsigned_reference.png"))
        arena = load_rgb(os.path.join(ROOT, "refs/arena_panel.png"))
        moved = arena.copy()
        patch = moved[730:905, 1000:1280].copy()
        moved[580:900, 835:1655] = [66, 65, 99]
        moved[600:775, 880:1160] = patch
        cy = load_rgb(os.path.join(ROOT, "tests/fixtures/courtyard_1909.png"))
        cls.frames = {"home": home, "arena": arena, "moved_arena": moved, "cy": cy}

    def test_clicks_only_recognized_entry_and_close_x_then_reads_both_currencies(self):
        for label, arena_key in (("original", "arena"), ("moved", "moved_arena")):
            with self.subTest(layout=label):
                frames = {"home": self.frames["home"], "arena": self.frames[arena_key], "cy": self.frames["cy"]}
                ctx = FakeGameCtx(frames, CFG)
                ctrl = CourtyardController(ctx, sleep=lambda _s: None)
                result = ctrl.run()
                self.assertEqual(result["status"], "verified")
                self.assertTrue(result["home_verified"])
                self.assertEqual(result["currencies"]["play"]["value"], 12)
                self.assertEqual(result["currencies"]["create"]["value"], 156)
                self.assertEqual(ctx.tap_keys, ["home_arena"])
                expected_entry = find_creative_entry(frames["arena"])["center"]
                expected_close = find_cy_close(frames["cy"])["center"]
                self.assertEqual(len(ctx.taps), 2, ctx.taps)
                self.assertAlmostEqual(ctx.taps[0][0], expected_entry[0], delta=1)
                self.assertAlmostEqual(ctx.taps[0][1], expected_entry[1], delta=1)
                self.assertAlmostEqual(ctx.taps[1][0], expected_close[0], delta=1)
                self.assertAlmostEqual(ctx.taps[1][1], expected_close[1], delta=1)
                self.assertIn("home_arena", ctx.tap_keys)
                self.assertIn("右上角", ctx.taps[1][2])
                self.assertTrue(any(tag.endswith("home_after") for tag in ctx.evidence), ctx.evidence)


class CourtyardServiceTest(unittest.TestCase):
    def setUp(self):
        base = os.path.join(ROOT, "tests", ".tmp")
        os.makedirs(base, exist_ok=True)
        self.root = os.path.join(base, "courtyard-" + uuid.uuid4().hex)
        os.makedirs(self.root)
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))
        self.svc = AppService(db_path=os.path.join(self.root, "t.db"), start_worker=False, logger=lambda m: None)
        self.addCleanup(self.svc.close)
        self.store = self.svc.store
        self.controller_calls = 0
        self.home_gray = np.full((108, 192), 100.0, dtype=np.float32)
        self.home_rgb = np.zeros((108, 192, 3), dtype=np.uint8)
        self.svc._make_ctx = lambda rt: types.SimpleNamespace(
            ensure_device=lambda: None, frame=lambda force=False: self.home_gray, rgb=lambda: self.home_rgb,
            matcher=None, threshold=0.75)

    def _run_with(self, result=None, exc=None):
        test_case = self

        class Stub:
            def __init__(self, ctx, log=None, on_progress=None):
                test_case.controller_calls += 1
                self.result = dict(result or {})
            def run(self):
                if exc is not None:
                    raise exc
                return self.result

        task = self.store.create_task("courtyard", "run", {})
        rt = TaskRuntime(self.store, task, logger=lambda m: None)
        with mock.patch("pvz2.states.classify", return_value=("home", 0.95)), \
                mock.patch("pvz2.courtyard.CourtyardController", Stub):
            try:
                return self.svc._run_courtyard(task, rt), None, Stub
            except Exception as error:
                return None, error, Stub

    def test_readings_persist_overview_shows_delta_and_retry_is_allowed(self):
        first = {"status": "verified", "verification": "currencies_read_home_verified",
                 "home_verified": True, "evidence": ["a.png", "b.png"],
                 "currencies": {"play": {"value": 0}, "create": {"value": 180}}}
        got, error, Stub = self._run_with(first)
        self.assertIsNone(error)
        self.assertEqual(got["status"], "verified")
        latest = self.store.latest_courtyard_run()
        self.assertEqual((latest["status"], latest["play_coin"], latest["create_coin"]),
                         ("verified", 0, 180))
        first_id = latest["task_id"]
        ov = self.svc.overview()
        self.assertEqual(ov["courtyard"]["latest_run"]["delta"], None)

        second = {"status": "verified", "verification": "currencies_read_home_verified",
                  "home_verified": True, "evidence": ["c.png"],
                  "currencies": {"play": {"value": 12}, "create": {"value": 156}}}
        got, error, Stub = self._run_with(second)
        self.assertIsNone(error)
        self.assertEqual(self.controller_calls, 2, "创意庭院可重新核对，不做同日锁")
        latest = self.store.latest_courtyard_run()
        self.assertEqual((latest["play_coin"], latest["create_coin"]), (12, 156))
        ov = self.svc.overview()
        self.assertEqual(ov["courtyard"]["latest_run"]["delta"],
                         {"play": 12, "create": -24, "from_task": first_id})
        self.assertEqual([(r["play_coin"], r["create_coin"]) for r in ov["courtyard"]["history"]],
                         [(12, 156), (0, 180)])
        feat = next(f for f in ov["features"] if f["id"] == "courtyard")
        self.assertEqual((feat["status"], [a["id"] for a in feat["actions"]]), ("ready", ["run"]))

    def test_failed_read_is_stored_failed_and_can_retry(self):
        failed = CourtyardError("未能读取两种货币", result={
            "status": "failed", "verification": "currency_unreadable", "home_verified": True,
            "currencies": {"play": {"value": None}, "create": {"value": None}}, "evidence": []})
        got, error, _ = self._run_with(exc=failed)
        self.assertIsNone(got)
        self.assertIsInstance(error, CourtyardError)
        latest = self.store.latest_courtyard_run()
        self.assertEqual((latest["status"], latest["play_coin"], latest["create_coin"], latest["verification"]),
                         ("failed", None, None, "currency_unreadable"))
        ok = {"status": "verified", "verification": "currencies_read_home_verified", "home_verified": True,
              "currencies": {"play": {"value": 12}, "create": {"value": 156}}}
        got, error, _ = self._run_with(ok)
        self.assertIsNone(error)
        self.assertEqual((self.store.latest_courtyard_run()["play_coin"],
                          self.store.latest_courtyard_run()["create_coin"]), (12, 156))


if __name__ == "__main__":
    unittest.main()
