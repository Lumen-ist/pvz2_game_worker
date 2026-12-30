"""金币工坊的时序、截图复用和种植核对，无需 ADB。"""

import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from pvz2.coinfarm.controller import CoinfarmController
from pvz2.coinfarm.vision import CoinfarmVision, CounterReading
from pvz2.context import Context


class CoinfarmTimingTests(unittest.TestCase):
    def setUp(self):
        cfg = json.loads((Path(__file__).resolve().parents[1] / "config.json").read_text(encoding="utf-8"))
        self.c = CoinfarmController(SimpleNamespace(log=Mock()), cfg)
        self.c._assert_game_active = Mock()
        self.c.vision = Mock()
        sleeper = patch("pvz2.coinfarm.controller.time.sleep")
        sleeper.start()
        self.addCleanup(sleeper.stop)

    def test_slow_capture_keeps_same_rgb_until_new_sample_requested(self):
        ctx = Context.__new__(Context)
        ctx._gray = None
        ctx.capture = Mock(side_effect=[(None, "rgb1", "gray1"), (None, "rgb2", "gray2")])
        with patch("pvz2.context.time.monotonic", side_effect=[0, .65, .66, .69, 1.34]):
            self.assertEqual(ctx.frame(force=True), "gray1")
            self.assertEqual(ctx.rgb(), "rgb1")
            self.assertEqual(ctx.frame(force=True), "gray2")
        self.assertEqual(ctx.capture.call_count, 2)

    def test_counts_only_plausible_sun_costs(self):
        for before, after, expected in [(2500, 1525, 15), (2500, 1915, 9), (2000, 1155, 13),
                                        (2500, 1693, None), (None, 1525, None), (2500, None, None),
                                        (2500, 2500, None), (2500, 1460, None), (2500, 2565, None)]:
            with self.subTest(before=before, after=after):
                self.c.vision.read_sun.return_value.value = after
                trigger = {"sun_before": before}
                self.c._record_plant_count(trigger, "opening")
                self.assertEqual(trigger["verified_plants"], expected)
                self.assertEqual(trigger["plants_observed"], expected)

    def test_start_verification_reuses_first_frame_even_if_banner_lingers(self):
        c = self.c
        c.frame = Mock(side_effect=["first", "next"])
        c.vision.has_start_wave_button.return_value = False
        c.vision.is_ready_banner.side_effect = [(True, .96), (False, .5)]
        c.vision.read_sun.return_value.value = 1525
        trigger = {"sun_before": 2500}
        c._confirm_burst_start(trigger)
        self.assertEqual(trigger["verified_plants"], 15)
        c.vision.read_sun.assert_called_once_with("first")
        self.assertEqual(c.frame.call_count, 2)

    def test_chooser_reuses_first_hit_and_waits_for_a_distinct_sample(self):
        c = self.c
        c._deck_checked = True
        c.frame = Mock(side_effect=["hit", "fresh"])
        c.vision.has_chooser.return_value = True
        c.vision.match.return_value = (1.0, (0, 0))
        c.vision.is_purple_button.return_value = True
        self.assertEqual(c._wait_chooser_ready(2, "选卡页"), "fresh")
        self.assertEqual(c.frame.call_count, 2)
        c.vision.deck_filled_count.assert_not_called()

    def test_counter_evidence_uses_last_valid_frame_before_disappearance(self):
        c = self.c
        c.last_known_balance = 10000
        c.frame = Mock(side_effect=["valid", "hidden", "swept"])
        gone = CounterReading(False, None, "", "")
        c.vision.read_counter.side_effect = [CounterReading(True, 15000, "15,000", "a"), gone, gone]
        c._run_sweeps = Mock(return_value=(19, 2.6))
        c._save = Mock(return_value="proof.png")
        result = c._collect_until_stable(0, 1)
        self.assertEqual(result["final_value"], 15000)
        self.assertEqual(c._run_sweeps.call_count, 2)
        c._save.assert_called_once_with("coinfarm_round01_coins_visible", rgb="valid")

    def test_button_only_counts_pixels_inside_box(self):
        vision = CoinfarmVision()
        rgb = np.zeros((20, 20, 3), dtype=np.uint8)
        rgb[:10, :10] = (160, 40, 190)
        self.assertTrue(vision.is_purple_button(rgb, (0, 0, 10, 10)))
        self.assertFalse(vision.is_purple_button(rgb, (10, 10, 20, 20)))
        self.assertFalse(vision.is_purple_button(rgb, (20, 20, 30, 30)))
