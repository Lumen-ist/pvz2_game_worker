"""速种后过渡帧、人工选卡与后续重开，全部在离线假设备上运行。"""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from pvz2.coinfarm.controller import (
    CoinfarmController, CoinfarmError, CoinfarmGameGoneError, CoinfarmInterruptedError,
    TriggerMissedError, _StopRequested,
)


class CoinfarmStartTests(unittest.TestCase):
    def setUp(self):
        sleeper = patch("pvz2.coinfarm.controller.time.sleep")
        sleeper.start()
        self.addCleanup(sleeper.stop)
        cfg = {"coinfarm": {
            "ui": {"start_wave": [1660, 155]}, "cells": [[705, 235]],
            "trigger_max_attempts": 2, "max_golden_trigger_retries": 1,
        }}
        self.c = c = CoinfarmController(SimpleNamespace(log=Mock()), cfg)
        c.vision = Mock()
        c.vision.has_start_wave_button.side_effect = lambda f: f[0]
        c.vision.is_ready_banner.side_effect = lambda f, threshold: (f[1] >= threshold, f[1])
        c._save = Mock(return_value="evidence.png")
        c._tap = Mock()
        self.trigger = {"trigger_at": 0, "sent_taps": 31}

    def test_fading_banner_after_success_does_not_fail_or_tap_again(self):
        for button in (False, True):
            with self.subTest(button=button):
                self.c.frame = Mock(side_effect=[(button, .944), (False, .678)])
                self.c._confirm_burst_start(self.trigger)
                self.c._tap.assert_not_called()
                self.c._save.assert_not_called()
                self.assertEqual(len(self.trigger["start_checks"]), 2)
                self.assertEqual(self.trigger["trigger_at"], 0)

    def test_stuck_button_and_banner_allow_one_confirmed_retry(self):
        self.c.frame = Mock(side_effect=[(True, .98), (True, .97), (False, .68)])
        self.c._confirm_burst_start(self.trigger)
        self.assertEqual(self.c._tap.call_args.args, (1660, 155))
        self.assertEqual(self.c._tap.call_count, 1)
        self.assertGreater(self.trigger["trigger_at"], 0)
        self.assertEqual(self.trigger["sent_taps"], 32)

    def test_ambiguous_or_stuck_screen_stops_with_exact_frame(self):
        for rgb, taps in [((False, .99), 0), ((True, .7), 0), ((True, .99), 1)]:
            with self.subTest(rgb=rgb):
                self.c._tap.reset_mock()
                self.c.frame = Mock(return_value=rgb)
                with self.assertRaisesRegex(CoinfarmError, "未确认进入战斗"):
                    self.c._confirm_burst_start(self.trigger)
                self.assertEqual(self.c._tap.call_count, taps)
                self.assertIs(self.c._save.call_args.kwargs["rgb"], rgb)

    def test_focus_loss_stop_and_budget_prevent_extra_click(self):
        c = self.c
        c.frame = Mock(return_value=(True, .98))
        c.should_stop = lambda: True
        with self.assertRaises(_StopRequested):
            c._confirm_burst_start(self.trigger)
        c.should_stop = lambda: False
        c.round_deadline = 0
        with self.assertRaises(CoinfarmError):
            c._confirm_burst_start(self.trigger)
        c._assert_game_active = Mock(side_effect=CoinfarmInterruptedError("切出"))
        with self.assertRaises(CoinfarmInterruptedError):
            c._confirm_burst_start(self.trigger)
        c._tap.assert_not_called()

    def test_hidden_window_is_allowed_but_missing_process_triggers_recovery(self):
        c = self.c
        c.package = "test.game"
        c.ctx.adb = SimpleNamespace(current_focus=lambda: "null", pidof=Mock(side_effect=["123", ""]))
        c._assert_game_active()
        with self.assertRaises(CoinfarmGameGoneError):
            c._assert_game_active()

    def fake_game(self):
        c = self.c
        c.frame = Mock(return_value=(False, .96))
        c.vision.has_pause_menu.return_value = c.vision.has_chooser.return_value = False
        c.vision.plant_occupancy.return_value = {"occupied_count": 1, "occupied": [1], "pixel_counts": [20]}
        c.ensure_level18_on_map = Mock(return_value=(100, 100))
        c._refresh_run_baseline = Mock()
        c._enter_level = Mock()
        c._ensure_seed_lineup = Mock(return_value=("deck", {"prepared": False}))
        c._verify_deck = Mock()
        c._start_setup = Mock()
        c._wait_setup_unlock = Mock()
        c._burst_and_trigger = Mock(return_value=self.trigger)
        c._confirm_burst_start = Mock()
        c._collect_until_stable = Mock(return_value={"final_value": 1000, "final_counter": "1,000"})
        c._pause = Mock()
        c._finish_to_map_on_stop = Mock(return_value={"map_score": 1})
        c._restart_to_chooser = Mock()
        c._wait_manual_start = Mock(wraps=c._wait_manual_start)
        return c

    def test_manual_waits_once_even_when_first_round_needs_retry(self):
        c = self.fake_game()
        c.vision.is_ready_banner.side_effect = [(False, .3), (True, .99)]
        c._collect_until_stable.side_effect = [
            TriggerMissedError("漏中"), *[{"final_value": 1000, "final_counter": "1,000"}] * 2,
        ]
        result = c.run(2, manual_lineup=True)
        self.assertEqual(result["completed_rounds"], 2)
        self.assertEqual(result["lineup"], {"manual": True, "confirmed": True})
        self.assertFalse(result["deck_checked_once_at_start"])
        c._ensure_seed_lineup.assert_not_called()
        c._verify_deck.assert_not_called()
        c._wait_manual_start.assert_called_once()
        c._wait_setup_unlock.assert_called_once()
        self.assertEqual(c._start_setup.call_count, 2)  # 第一轮重试及第二轮
        c._tap.assert_not_called()

    def test_stop_while_waiting_returns_to_map_without_starting(self):
        c = self.fake_game()
        c.on_progress = lambda _, s: setattr(c, "should_stop", lambda: True) if s.startswith("等待人工选卡") else None
        result = c.run(1, manual_lineup=True)
        self.assertTrue(result["stopped_by_user"])
        self.assertFalse(result["lineup"]["confirmed"])
        self.assertEqual(result["completed_rounds"], 0)
        c._finish_to_map_on_stop.assert_called_once()
        c._burst_and_trigger.assert_not_called()

    def test_recovery_before_confirmation_waits_again_and_after_reuses(self):
        c = self.fake_game()
        c._recover_game_to_chooser = Mock()
        c.cfg["max_crash_recoveries"] = 2
        c.vision.is_ready_banner.side_effect = [CoinfarmGameGoneError("退出"), (True, .99)]
        c._burst_and_trigger.side_effect = [CoinfarmGameGoneError("退出"), self.trigger]
        result = c.run(1, manual_lineup=True)
        self.assertTrue(result["lineup"]["confirmed"])
        self.assertEqual(c._wait_manual_start.call_count, 2)
        c._start_setup.assert_called_once()
        c._ensure_seed_lineup.assert_not_called()

    def test_confirmed_resume_skips_wait_and_next_task_defaults_to_auto(self):
        c = self.fake_game()
        c.run(1, manual_lineup=True, manual_confirmed=True)
        c._wait_manual_start.assert_not_called()
        c._ensure_seed_lineup.assert_not_called()
        c._start_setup.assert_called_once()
        auto = c.run(2)
        c._ensure_seed_lineup.assert_called_once()
        c._verify_deck.assert_called_once()
        self.assertTrue(auto["deck_checked_once_at_start"])
        self.assertNotIn("manual", auto["lineup"])

    def test_chooser_stability_does_not_read_slots_in_manual_mode(self):
        c = self.c
        c._lineup_info = {"manual": True, "confirmed": False}
        c.vision.match.return_value = (.99, (480, 0))
        c.vision.is_purple_button.return_value = False
        c.cfg["chooser_min_settle_seconds"] = 0
        c.frame = Mock(return_value="chooser")
        self.assertEqual(c._wait_chooser_ready(1, "人工选卡"), "chooser")
        c.vision.deck_filled_count.assert_not_called()
        c.vision.deck_scores.assert_not_called()
