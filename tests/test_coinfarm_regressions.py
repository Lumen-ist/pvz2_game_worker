from __future__ import annotations

import json
import os
import time
import types
import unittest
from unittest import mock

from pvz2.adb import Adb
from pvz2.coinfarm.controller import (
    CoinfarmController,
    CoinfarmGameGoneError,
    CoinfarmInterruptedError,
    CoinfarmWorldLockedError,
    TriggerMissedError,
    _StopRequested,
)
from pvz2.coinfarm.vision import CoinfarmVision, CounterReading
from pvz2.vision import load_rgb

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REF = os.path.join(ROOT, "refs", "coinfarm")
FIX = os.path.join(ROOT, "tests", "fixtures")


def ref(name):
    return load_rgb(os.path.join(REF, name))


def fixture(name):
    return load_rgb(os.path.join(FIX, name))


class CoinfarmRegressionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
            cls.cfg = json.load(f)

    def controller(self):
        return CoinfarmController(types.SimpleNamespace(adb=types.SimpleNamespace(), log=lambda *a, **k: None, save_shot=lambda tag: tag + ".png"),
                                  self.cfg, log=lambda *a, **k: None)

    def test_current_focus_keeps_package_name_for_foreground_guard(self):
        adb = Adb("adb.exe")
        text = ("  mCurrentFocus=Window{8cc26 u0 com.popcap.pvz2cthdbk/"
                "com.popcap.pvz2cthddev.SexyAppActivity}\n  mFocusedApp=ActivityRecord{abc}\n")
        with mock.patch.object(adb, "shell", return_value=text):
            self.assertIn("com.popcap.pvz2cthdbk", adb.current_focus())

    def test_current_focus_skips_virtual_display_null_when_mumu_window_is_hidden(self):
        adb = Adb("adb.exe")
        # 2026-12-30 17:05 实机原样：隐藏 MuMu 窗口后先出现 1x1 display2 的 null，
        # 后面才是真正 display0 的游戏焦点。不能把第一个 null 当成用户切出。
        text = ("  Display: mDisplayId=2 rootTasks=0\n"
                "  mCurrentFocus=null\n  mFocusedApp=null\n"
                "  Display: mDisplayId=0 rootTasks=8\n"
                "  mCurrentFocus=Window{41f8ec u0 com.popcap.pvz2cthdbk/com.popcap.pvz2cthddev.SexyAppActivity}\n"
                "  mFocusedApp=ActivityRecord{b6a3489 u0 com.popcap.pvz2cthdbk/com.popcap.pvz2cthddev.SexyAppActivity t115}\n")
        with mock.patch.object(adb, "shell", return_value=text):
            self.assertIn("com.popcap.pvz2cthdbk", adb.current_focus())
            self.assertEqual(adb.current_focus().lower().count("null"), 0)

    def test_unknown_focus_alone_does_not_declare_user_interruption(self):
        c = self.controller()
        c.ctx.adb = types.SimpleNamespace(current_focus=lambda: "null", pidof=lambda pkg: "1234")
        c._assert_game_active()  # 不抛异常；仅进程/真正其它窗口才判定异常

    def test_retry_can_accept_cumulative_actual_gain_above_single_round_cap(self):
        """漏中重试实际到账会累计：旧基准407,318后读到417,318是+10,000的真实余额。"""
        c = self.controller()
        c.last_known_balance = 407_318
        c._run_sweeps = lambda: (19, 3.5)
        c.frame = lambda: object()
        c._save = lambda tag, **kw: tag + ".png"
        final = CounterReading(True, 417_318, "417,318", "fp-cumulative")
        absent = CounterReading(False, None, "", "")
        it = iter([final, final, absent, absent, absent])
        c.vision = types.SimpleNamespace(read_counter=lambda rgb: next(it))
        with mock.patch("pvz2.coinfarm.controller.time.sleep", lambda _: None):
            got = c._collect_until_stable(trigger_at=-1000.0, round_no=31)
        self.assertEqual(got["final_value"], 417_318)
        self.assertEqual(got["final_value"] - c.last_known_balance, 10_000)
        self.assertTrue(got["cycles"][0]["accepted"])
        self.assertEqual(got["cycles"][0]["value"], 417_318)

    def test_locked_world_still_has_index_but_target_lock_is_detected(self):
        v = CoinfarmVision()
        locked = fixture("coinfarm_galaxy_locked13.png")
        unlocked = ref("gal_slow_step7.png")
        blocked = fixture("coinfarm_galaxy_popup_blocked.png")
        self.assertEqual(v.galaxy_index(locked)[0], 13, "其他世界带锁不应妨碍按绿点识别索引")
        self.assertTrue(v.galaxy_page_visible(locked))
        self.assertTrue(v.galaxy_locked(locked))
        self.assertEqual(v.galaxy_index(unlocked)[0], 3)
        self.assertTrue(v.galaxy_page_visible(unlocked))
        self.assertFalse(v.galaxy_locked(unlocked), "已解锁的功夫世界不能被当成本世界锁定")
        self.assertFalse(v.galaxy_page_visible(blocked), "公告遮挡的自由地图不是星系页")

    def test_galaxy_wait_ignores_transient_expected_index_until_settled(self):
        c = self.controller()
        c.frame = lambda: object()
        seq = iter([(14, 1226.1), (15, 1271.2), (13, 1181.1), (13, 1181.2), (13, 1181.15)])
        c.vision = types.SimpleNamespace(galaxy_index=lambda rgb: next(seq))
        clock = {"t": 0.0}
        with mock.patch("pvz2.coinfarm.controller.time.monotonic", side_effect=lambda: clock["t"]), \
                mock.patch("pvz2.coinfarm.controller.time.sleep",
                           side_effect=lambda s: clock.__setitem__("t", clock["t"] + s)):
            idx, _x = c._wait_galaxy_stable(4.0, changed_from=14)
        self.assertEqual(idx, 13, "不能把滑过15的过渡帧当成到站；必须等真实索引13连续稳定")
        self.assertGreaterEqual(clock["t"], 0.18 * 4)

    def _galaxy_controller(self, state, swipes, logs, taps):
        c = self.controller()
        c.frame = lambda: object()
        c._tap = lambda x, y, why="": taps.append((x, y, why))

        def swipe(x1, y1, x2, y2, ms):
            swipes.append((x1, y1, x2, y2, ms))
            if state.get("retry_mode") == "same_then_ok" and len(swipes) == 1:
                return
            if state.get("retry_mode") == "wrong_first" and len(swipes) == 1:
                state["idx"] = 13
                return
            state["idx"] = (state["idx"] + 1) % 18

        c._swipe = swipe
        c.log = lambda message, level="info", data=None: logs.append((level, message))
        c.vision = types.SimpleNamespace(
            galaxy_index=lambda rgb: (state["idx"], 595.6 + 45.03 * state["idx"]),
            galaxy_locked=lambda rgb: False,
            galaxy_kungfu=lambda rgb: (0.95, (965, 547)),
        )
        return c

    def test_galaxy_wrong_first_page_replans_from_actual_until_target(self):
        state = {"idx": 14, "retry_mode": "wrong_first"}
        swipes, logs, taps = [], [], []
        c = self._galaxy_controller(state, swipes, logs, taps)
        clock = {"t": 0.0}
        with mock.patch("pvz2.coinfarm.controller.time.monotonic", side_effect=lambda: clock["t"]), \
                mock.patch("pvz2.coinfarm.controller.time.sleep",
                           side_effect=lambda s: clock.__setitem__("t", clock["t"] + s)):
            c._navigate_galaxy_to_kungfu()
        self.assertEqual(state["idx"], 3)
        self.assertEqual(len(swipes), 9, "首滑实际退到13后，按13→3重新规划8步，共9次滑动")
        self.assertEqual([(x, y) for x, y, _ in taps],
                         [tuple(c.ui["galaxy_kungfu"]), tuple(c.ui["world_enter"])])
        self.assertTrue(any("按真实停稳位置重新规划" in m for _, m in logs), logs)

    def test_galaxy_same_page_retries_once_with_fallback_swipe(self):
        state = {"idx": 14, "retry_mode": "same_then_ok"}
        swipes, logs, taps = [], [], []
        c = self._galaxy_controller(state, swipes, logs, taps)
        clock = {"t": 0.0}
        with mock.patch("pvz2.coinfarm.controller.time.monotonic", side_effect=lambda: clock["t"]), \
                mock.patch("pvz2.coinfarm.controller.time.sleep",
                           side_effect=lambda s: clock.__setitem__("t", clock["t"] + s)):
            c._navigate_galaxy_to_kungfu()
        self.assertEqual(state["idx"], 3)
        self.assertEqual(len(swipes), 8, "原7步中有一步未移动，只用回退参数重试一次后再走剩余6步")
        self.assertEqual(swipes[0], tuple(c.ui["galaxy_swipe"]))
        self.assertEqual(swipes[1], tuple(c.ui["galaxy_swipe_retry"]), "原地未动才使用回退滑动参数")
        self.assertTrue(any("再试一次" in m for _, m in logs), logs)

    def test_galaxy_same_page_twice_does_not_loop_forever(self):
        state = {"idx": 14, "retry_mode": "never"}
        swipes, logs, taps = [], [], []
        c = self._galaxy_controller(state, swipes, logs, taps)
        original_swipe = c._swipe

        def stay(*args):
            swipes.append(args)
            # Both the gentle and fallback swipes fail to move this account's carousel.
            return

        c._swipe = stay
        clock = {"t": 0.0}
        with mock.patch("pvz2.coinfarm.controller.time.monotonic", side_effect=lambda: clock["t"]), \
                mock.patch("pvz2.coinfarm.controller.time.sleep",
                           side_effect=lambda s: clock.__setitem__("t", clock["t"] + s)):
            with self.assertRaises(Exception) as got:
                c._navigate_galaxy_to_kungfu()
        self.assertEqual(len(swipes), 2)
        self.assertIn("两次均未离开", str(got.exception))

    def test_navigation_popup_cleanup_and_locked_target_error(self):
        c = self.controller()
        popup = fixture("coinfarm_galaxy_popup_blocked.png")
        clean_map = ref("31_map_current.png")
        taps = []
        c.frame = lambda: clean_map if taps else popup
        c._tap = lambda x, y, why="": taps.append((x, y, why))
        with mock.patch("pvz2.coinfarm.controller.time.sleep", lambda _: None):
            got = c._clear_galaxy_popups(popup)
        self.assertIs(got, clean_map)
        self.assertEqual(taps[0][:2], (1642, 91), "先点通过校验的金色关闭控件，不盲点被遮挡的星系按钮")

        c = self.controller()
        taps = []
        c.frame = lambda: object()
        c._tap = lambda x, y, why="": taps.append((x, y, why))
        c.vision = types.SimpleNamespace(
            galaxy_index=lambda rgb: (3, 730.75),
            galaxy_locked=lambda rgb: True,
            galaxy_kungfu=lambda rgb: (0.95, (965, 547)),
        )
        clock = {"t": 0.0}
        with mock.patch("pvz2.coinfarm.controller.time.monotonic", side_effect=lambda: clock["t"]), \
                mock.patch("pvz2.coinfarm.controller.time.sleep",
                           side_effect=lambda s: clock.__setitem__("t", clock["t"] + s)):
            with self.assertRaises(CoinfarmWorldLockedError) as got:
                c._navigate_galaxy_to_kungfu()
        self.assertIn("功夫世界未解锁", str(got.exception))
        self.assertEqual(taps, [], "目标世界锁定后不得再点击进入")

    def test_manual_interference_and_crash_are_distinguished(self):
        c = self.controller()
        c.ctx.adb = types.SimpleNamespace(
            current_focus=lambda: "Window{launcher app.lawnchair}",
            pidof=lambda pkg: "1234",
        )
        with self.assertRaises(CoinfarmInterruptedError) as got:
            c._assert_game_active()
        self.assertIn("用户中断/离开游戏", str(got.exception))
        self.assertFalse(c.in_pause_menu)

        c.ctx.adb = types.SimpleNamespace(
            current_focus=lambda: "Window{launcher app.lawnchair}",
            pidof=lambda pkg: "",
        )
        with self.assertRaises(CoinfarmGameGoneError):
            c._assert_game_active()

    def test_crash_reopens_once_and_fails_clearly_if_it_recurs(self):
        c = self.controller()
        c._run_once = mock.Mock(side_effect=[CoinfarmGameGoneError("native crash"), {"ok": True}])
        c._recover_game_to_chooser = mock.Mock(return_value=object())
        got = c.run(rounds=1)
        self.assertEqual(got, {"ok": True})
        self.assertEqual(c._recover_game_to_chooser.call_count, 1)
        self.assertEqual(c._run_once.call_args_list, [mock.call(1, resume=False), mock.call(1, resume=True)])

        c = self.controller()
        c._run_once = mock.Mock(side_effect=CoinfarmGameGoneError("native crash"))
        c._recover_game_to_chooser = mock.Mock(return_value=object())
        with self.assertRaises(Exception) as got:
            c.run(rounds=1)
        self.assertEqual(c._recover_game_to_chooser.call_count, 1, "只重开尝试一次，不能无限重启")
        self.assertIn("重新打开尝试1次仍无效", str(got.exception))

    def test_cancel_during_missed_window_does_not_pause_retry_or_restart_again(self):
        c = self.controller()
        state = {"cancel": False}
        c.should_stop = lambda: state["cancel"]
        c._start_setup = lambda: None
        c._burst_and_trigger = lambda rn: {"trigger_at": -1000.0, "verified_plants": None}
        c.frame = lambda: object()
        c._save = lambda tag, **kw: tag + ".png"
        c.vision = types.SimpleNamespace(is_ready_banner=lambda rgb, threshold=0.94: (False, 0.0))
        calls = []

        def missed(*args, **kwargs):
            calls.append("collect")
            state["cancel"] = True
            raise TriggerMissedError("simulated missed")

        c._collect_until_stable = missed
        c._pause = mock.Mock(side_effect=AssertionError("stop check must happen before preparing retry"))
        c._restart_to_chooser = mock.Mock(side_effect=AssertionError("must not open another retry"))
        with mock.patch("pvz2.coinfarm.controller.time.sleep", lambda _: None):
            with self.assertRaises(_StopRequested):
                c._execute_round(31, 10.0)
        self.assertEqual(calls, ["collect"])
        self.assertFalse(c._restart_to_chooser.called)

    def test_checkpoint_keeps_partial_completed_rounds_on_failure(self):
        c = self.controller()
        seen = []
        c.on_checkpoint = lambda result: seen.append(result)
        c.run_baseline = 407_318
        c.last_known_balance = 417_318
        c._requested_rounds = 300
        c._completed = 30
        c._records = [{"round": 30, "coins_gained": 10_000}]
        result = c._checkpoint()
        self.assertEqual(result["completed_rounds"], 30)
        self.assertEqual(result["coins_gained"], 10_000)
        self.assertEqual(result["coin_balance_after"], 417_318)
        self.assertEqual(seen[-1]["rounds"][0]["coins_gained"], 10_000)

    def test_stop_after_settled_round_returns_map_without_restarting(self):
        c = self.controller()
        events, logs = [], []
        state = {"cancel": False}
        c.log = lambda message, level="info", data=None: logs.append((level, message))
        c.on_progress = lambda p, s: None
        c.should_stop = lambda: state["cancel"]
        c.frame = lambda: object()
        c._save = lambda tag, **kw: tag + ".png"
        c.vision = types.SimpleNamespace(
            has_chooser=lambda rgb: True,
            has_pause_menu=lambda rgb: c.in_pause_menu,
            is_ready_banner=lambda rgb, threshold=0.94: (False, 0.0),
            plant_occupancy=lambda *a, **k: {"occupied_count": 15, "occupied": list(range(15)), "pixel_counts": []},
        )

        def tap(x, y, why=""):
            events.append("tap:" + why)
            if "暂停" in why:
                c.in_pause_menu = True

        c._tap = tap
        c._read_map_balance_checked = lambda **kw: (CounterReading(True, 6_200_000, "6,200,000", "fp-map"), object())
        exits = []

        def exit_to_map():
            exits.append(c.last_known_balance)
            c.in_pause_menu = False
            return {"ok": True}

        c._exit_to_map = exit_to_map

        def ensure():
            c._refresh_run_baseline()
            return (960, 640)

        c.ensure_level18_on_map = ensure
        c._enter_level = lambda center: object()
        c._ensure_seed_lineup = lambda rgb: (rgb, {"prepared": False, "reused_saved": True, "filled_count": 8})
        c._verify_deck = lambda rgb: None
        c._start_setup = lambda: None
        c._burst_and_trigger = lambda rn: {"trigger_at": time.monotonic(), "verified_plants": None}

        def collect(*args, **kwargs):
            return {"final_value": 6_205_000, "final_counter": "6,205,000", "cycles": [],
                    "evidence": "", "rejected_readings": []}

        def pause():
            c.in_pause_menu = True
            state["cancel"] = True  # 模拟本轮刚结算、用户点停止
            events.append("pause")

        c._collect_until_stable = collect
        c._pause = pause
        c._restart_to_chooser = mock.Mock(side_effect=AssertionError("已停止后不能开下一轮"))
        with mock.patch("pvz2.coinfarm.controller.time.sleep", lambda _: None):
            got = c.run(rounds=5)
        self.assertTrue(got["stopped_by_user"])
        self.assertEqual(got["completed_rounds"], 1)
        self.assertEqual(got["coins_gained"], 5_000)
        self.assertFalse(c._restart_to_chooser.called)
        self.assertEqual(exits, [None, 6_205_000], "启动前回地图尚无本次起点，停止后返回地图一次")
        self.assertEqual(got["exit"], {"ok": True})
        self.assertTrue(any("按用户请求停止" in m for _, m in logs), logs)


if __name__ == "__main__":
    unittest.main()
