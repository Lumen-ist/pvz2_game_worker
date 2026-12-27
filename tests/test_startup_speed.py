from __future__ import annotations

import json
import os
import struct
import time
import types
import unittest
from unittest import mock

import numpy as np

from pvz2.context import Context
from pvz2.errors import StepError
from pvz2.modules.open_game import OpenGame
from pvz2.framework.runtime import TaskCancelled
from pvz2.states import classify
from pvz2.vision import raw_screencap_to_rgb
from pvz2.vision import Matcher, load_rgb, rgb_to_gray

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class RawFrameDecodeTest(unittest.TestCase):
    def test_rgba_raw_frame_to_rgb_validates_and_preserves_channel_order(self):
        pixels = bytes([10, 20, 30, 255, 40, 50, 60, 128])
        data = struct.pack("<IIII", 2, 1, 1, 1) + pixels
        got = raw_screencap_to_rgb(data)
        self.assertEqual(got.shape, (1, 2, 3))
        self.assertEqual(got.tolist(), [[[10, 20, 30], [40, 50, 60]]])
        with self.assertRaises(ValueError):
            raw_screencap_to_rgb(struct.pack("<IIII", 2, 1, 2, 1) + pixels)
        with self.assertRaises(ValueError):
            raw_screencap_to_rgb(data[:-1])


class FakeAdb:
    def __init__(self, online=False, boot=True):
        self.online = online
        self.boot = boot
        self.calls = []

    def start_server(self):
        self.calls.append("start_server")

    def is_online(self):
        self.calls.append("is_online")
        return self.online

    def connect(self, addr):
        self.calls.append(("connect", addr))
        self.online = True
        return "connected"

    def boot_completed(self):
        self.calls.append("boot_completed")
        return self.boot


def bare_context(adb):
    ctx = Context.__new__(Context)
    ctx.cfg = {
        "adb": {"serial": "127.0.0.1:16384"},
        "mumu": {"manager": "unused.exe", "manager_timeout_seconds": 0.1,
                 "launch_probe_timeout_seconds": 2, "launch_failure_grace_seconds": 0.02},
        "timing": {"boot_timeout": 5},
    }
    ctx.adb = adb
    ctx.log = lambda message: None
    ctx._device_ready = False
    ctx.timing = ctx.cfg["timing"]
    return ctx


class DeviceFastPathTest(unittest.TestCase):
    def test_already_running_mumu_only_needs_adb_reconnect_not_relaunch(self):
        adb = FakeAdb(online=False, boot=True)
        ctx = bare_context(adb)
        ctx._adb_tcp_reachable = lambda: True
        ctx._verify_ready_resolution = mock.Mock()
        # 管理器确认可见进程在跑；只是ADB daemon不认识端口，绝不能重新开机。
        ctx.mumu_info = mock.Mock(return_value={"is_process_started": True, "is_android_started": True})
        ctx.launch_instance = mock.Mock(side_effect=AssertionError("不应再次开机"))
        ctx._launch_gui_fallback = mock.Mock(side_effect=AssertionError("不应启动GUI"))
        started = time.monotonic()
        ctx.ensure_device()
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 0.5)
        self.assertEqual(ctx.device_startup["mode"], "already_running_attached")
        self.assertFalse(ctx.device_startup["called_launcher"])
        self.assertEqual(ctx.mumu_info.call_count, 1, "首次建连查一次可见状态；同Context已就绪后缓存快返")
        self.assertEqual(adb.calls.count("start_server"), 1)
        self.assertEqual(sum(1 for c in adb.calls if isinstance(c, tuple) and c[0] == "connect"), 1)
        self.assertEqual(ctx._verify_ready_resolution.call_count, 1, "快路径连接后仍须校验分辨率")
        # 同一个Context的第二次调用完全缓存，不再启动ADB或查管理器。
        ctx.ensure_device()
        self.assertEqual(adb.calls.count("start_server"), 1)

    def test_dead_manager_and_fast_exiting_gui_fallback_fail_in_under_a_second_not_minutes(self):
        adb = FakeAdb(online=False, boot=False)
        ctx = bare_context(adb)
        ctx._adb_tcp_reachable = lambda: False
        ctx.mumu_info = lambda: {}
        ctx._mumu_cli_error = "MuMuManager info 异常退出 0xC0000409"

        def dead_launch():
            ctx._mumu_cli_error = "MuMuManager launch 异常退出 0xC0000409"
            return False

        proc = types.SimpleNamespace(returncode=3221226505, poll=lambda: 3221226505)
        ctx.launch_instance = dead_launch
        ctx._launch_gui_fallback = lambda: proc
        started = time.monotonic()
        with self.assertRaises(StepError) as got:
            ctx.ensure_device()
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 1.0, "管理器崩溃应快速失败，绝不能重演旧版368秒")
        self.assertIn("0xC0000409", str(got.exception))
        self.assertIn("快速停止", str(got.exception))

    def test_dynamic_adb_port_is_adopted_without_relaunching_visible_instance(self):
        adb = FakeAdb(online=False, boot=True)
        ctx = bare_context(adb)
        ctx.mumu_info = mock.Mock(return_value={
            "is_process_started": True, "is_android_started": True,
            "adb_host_ip": "127.0.0.1", "adb_port": 16385,
        })
        ctx._adb_tcp_reachable = lambda: True
        ctx._verify_ready_resolution = mock.Mock()
        ctx.launch_instance = mock.Mock(side_effect=AssertionError("可见实例已启动，只需按上报端口重连"))
        ctx.ensure_device()
        self.assertTrue(any(isinstance(c, tuple) and c == ("connect", "127.0.0.1:16385") for c in adb.calls))
        self.assertEqual(ctx.cfg["adb"]["serial"], "127.0.0.1:16385")
        self.assertEqual(ctx.device_startup["mode"], "already_running_attached")
        self.assertFalse(ctx.device_startup["called_launcher"])
        ctx._verify_ready_resolution.assert_called_once()

    def test_adb_online_but_only_headless_reopens_visible_and_waits_new_port(self):
        adb = FakeAdb(online=True, boot=True)
        ctx = bare_context(adb)
        hidden = {"is_process_started": False, "is_android_started": False, "adb_port": 16384}
        visible = {"is_process_started": True, "is_android_started": True,
                   "adb_host_ip": "127.0.0.1", "adb_port": 16385, "main_wnd": "00C20BFC"}
        calls = {"info": 0, "launch": 0}

        def info():
            calls["info"] += 1
            return hidden if calls["launch"] == 0 else visible

        def launch():
            calls["launch"] += 1
            return True

        ctx.mumu_info = info
        ctx.launch_instance = launch
        ctx._adb_tcp_reachable = lambda: True
        ctx._verify_ready_resolution = mock.Mock()
        ctx.ensure_device()
        self.assertEqual(calls["launch"], 1, "ADB在线不等于可见：Headless残留必须重新拉起一次")
        self.assertEqual(ctx.device_startup["mode"], "restarted_visible_from_headless")
        self.assertTrue(ctx.device_startup["called_launcher"])
        self.assertTrue(ctx.device_startup["visible_restart"])
        self.assertEqual(ctx.device_startup["adb_serial"], "127.0.0.1:16385")
        self.assertEqual(ctx.cfg["adb"]["serial"], "127.0.0.1:16385")
        self.assertTrue(any(isinstance(c, tuple) and c == ("connect", "127.0.0.1:16385") for c in adb.calls))
        ctx._verify_ready_resolution.assert_called_once()


class FakeClock:
    now = 100.0

    @classmethod
    def monotonic(cls):
        return cls.now

    @classmethod
    def sleep(cls, seconds):
        cls.now += max(float(seconds), 0.01)


class FakeOpenCtx:
    def __init__(self):
        self.cfg = {
            "open_game": {"poll_seconds": 0.3, "quiet_seconds": 8.0, "action_settle_seconds": 0.35,
                          "action_retry_seconds": 4.0, "popup_settle_seconds": 0.8, "orientation_poll_seconds": 0.25},
            "popup_guard": {"max_dismissals": 20, "max_same_attempts": 2, "same_frame_delta": 1.5,
                            "unknown_grace_seconds": 40.0, "home_min_mean": 75.0, "orientation_grace_seconds": 12.0},
            "screen": {"width": 1920, "height": 1080},
        }
        self.timing = {"deadline": 240, "poll": 1.0, "quiet_seconds": 18}
        self.gray = np.full((1080, 1920), 100.0, dtype=np.float32)
        self.taps = []
        self.clicks = 0
        self.matcher = None
        self.threshold = 0.75
        self.logs = []
        self.log = self.logs.append

    def frame(self, force=False):
        FakeClock.now += 0.25  # 模拟一次真实原始截图耗时
        return self.gray

    def rgb(self):
        return None

    def check_resolution(self, gray):
        pass

    def tap_key(self, key, why):
        self.taps.append(key)
        self.clicks += 1
        return True


class OpenGameFastLoopTest(unittest.TestCase):
    def test_action_taps_once_each_and_no_six_second_sleeps(self):
        ctx = FakeOpenCtx()
        FakeClock.now = 100.0
        seq = ["login", "login", "title", "title"]  # 连续重复帧也不能重复点击

        def fake_classify(matcher, gray, threshold, rgb=None, evidence=None):
            return (seq.pop(0) if seq else "home"), 0.99

        with mock.patch("pvz2.modules.open_game.time", FakeClock), \
                mock.patch("pvz2.modules.open_game.classify", side_effect=fake_classify):
            ok = OpenGame(ctx)._reach_home()
        self.assertTrue(ok)
        self.assertEqual(ctx.taps, ["login_official", "start_game"])
        self.assertLess(FakeClock.now - 100.0, 14.0)
        # 原版两条固定 sleep(2+4)，再加 18 秒安静窗；新路径同场景应明显低于旧总时长。
        self.assertLess(FakeClock.now - 100.0, 8 + 6)

    def test_taptap_login_mode_taps_taptap_button(self):
        ctx = FakeOpenCtx()
        ctx.cfg["game"] = {"login_mode": "taptap"}
        FakeClock.now = 100.0
        seq = ["login", "login", "title", "title"]

        def fake_classify(matcher, gray, threshold, rgb=None, evidence=None):
            return (seq.pop(0) if seq else "home"), 0.99

        with mock.patch("pvz2.modules.open_game.time", FakeClock), \
                mock.patch("pvz2.modules.open_game.classify", side_effect=fake_classify):
            ok = OpenGame(ctx)._reach_home()
        self.assertTrue(ok)
        self.assertEqual(ctx.taps, ["login_taptap", "start_game"])

    def test_popup_reuses_classified_control_and_short_settle(self):
        ctx = FakeOpenCtx()
        ctx.check_resolution = lambda gray: None
        FakeClock.now = 200.0
        control = types.SimpleNamespace(x=1642, y=91, width=65, height=47)
        seq = ["popup_generic"]
        calls = []

        def fake_classify(matcher, gray, threshold, rgb=None, evidence=None):
            if seq:
                seq.pop(0)
                evidence["controls"] = [control]
                return "popup_generic", 0.97
            return "home", 0.94

        def fake_dismiss(context, why="弹窗", evidence=True, settle_seconds=None, control=None):
            calls.append((control, settle_seconds))
            return True

        ctx.close_controls = mock.Mock(side_effect=AssertionError("应复用classify同帧结果，不重复查找"))
        with mock.patch("pvz2.modules.open_game.time", FakeClock), \
                mock.patch("pvz2.modules.open_game.classify", side_effect=fake_classify), \
                mock.patch("pvz2.modules.open_game.dismiss", side_effect=fake_dismiss):
            ok = OpenGame(ctx)._reach_home()
        self.assertTrue(ok)
        self.assertEqual(len(calls), 1)
        self.assertIs(calls[0][0], control)
        self.assertEqual(calls[0][1], 0.8)

    def test_real_bind_device_dialog_is_detected_before_title_and_stops_without_clicks(self):
        with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        matcher = Matcher(os.path.join(ROOT, "assets", "templates"), cfg["templates"])
        rgb = load_rgb(os.path.join(ROOT, "refs", "startup", "bind_device_required_20261219.png"))
        state, score = classify(matcher, rgb_to_gray(rgb), 0.75, rgb=rgb)
        self.assertEqual(state, "bind_device")
        self.assertGreater(score, 0.9)
        ctx = FakeOpenCtx()
        ctx.cfg["templates"] = cfg["templates"]
        ctx.matcher = matcher
        ctx.gray = rgb_to_gray(rgb)
        ctx.rgb = lambda: rgb
        ctx.save_shot = lambda tag: tag + ".png"
        FakeClock.now = 300.0
        with mock.patch("pvz2.modules.open_game.time", FakeClock):
            with self.assertRaises(StepError) as cm:
                OpenGame(ctx)._reach_home()
        self.assertIn("绑定设备", str(cm.exception))
        self.assertIn("不会自动点击绑定", str(cm.exception))
        self.assertEqual(ctx.taps, [], "安全阻断画面绝不能点确定、绑定或背后的开始游戏")
        self.assertEqual(ctx.clicks, 0)
        self.assertLess(FakeClock.now - 300.0, 2.0, "应第一帧立即识别停手，而不是等到超时")

    def test_title_with_unrecognized_blocker_stops_after_three_clicks(self):
        ctx = FakeOpenCtx()
        ctx.save_shot = lambda tag: tag + ".png"
        FakeClock.now = 400.0
        with mock.patch("pvz2.modules.open_game.time", FakeClock), \
                mock.patch("pvz2.modules.open_game.classify", return_value=("title", 0.99)):
            with self.assertRaises(StepError) as cm:
                OpenGame(ctx)._reach_home()
        self.assertEqual(ctx.taps, ["start_game", "start_game", "start_game"])
        self.assertIn("3次仍停在标题页", str(cm.exception))
        self.assertIn("未识别的新提示", str(cm.exception))

    def test_cancel_request_stops_open_game_loop_without_more_clicks(self):
        ctx = FakeOpenCtx()
        ctx.save_shot = lambda tag: tag + ".png"
        ctx.should_stop = lambda: True
        with mock.patch("pvz2.modules.open_game.time", FakeClock):
            with self.assertRaises(TaskCancelled):
                OpenGame(ctx)._reach_home()
        self.assertEqual(ctx.taps, [])
        self.assertEqual(ctx.clicks, 0)


class WedgedMuMuRecoveryTest(unittest.TestCase):
    def test_adb_offline_with_manager_started_triggers_one_official_restart_then_recovers(self):
        class StuckAdb(FakeAdb):
            def __init__(self):
                super().__init__(online=False, boot=True)
                self.recovered = False
                self.restarts = []
            def connect(self, addr):
                self.calls.append(("connect", addr))
                if self.recovered:
                    self.online = True
                    return "connected"
                return "failed to connect"
        adb = StuckAdb()
        ctx = bare_context(adb)
        ctx.cfg["mumu"].update({"offline_restart_after_seconds": 30, "manager_timeout_seconds": 7,
                                "launch_probe_timeout_seconds": 90})
        ctx.timing["boot_timeout"] = 90
        ctx._adb_tcp_reachable = lambda: True
        ctx._verify_ready_resolution = mock.Mock()
        ctx.mumu_info = lambda: {"is_process_started": True, "is_android_started": True,
                                 "adb_port": 16384, "player_state": "start_finished"}
        def mumu_cli(args, timeout):
            adb.restarts.append(list(args))
            if "restart" in args:
                adb.recovered = True
                return types.SimpleNamespace(returncode=0, stdout=b'{"errcode":0}', stderr=b"")
            return types.SimpleNamespace(returncode=0, stdout=b"{}", stderr=b"")
        ctx._mumu_cli = mumu_cli
        FakeClock.now = 1000.0
        with mock.patch("pvz2.context.time", FakeClock):
            ctx.ensure_device()
        self.assertEqual(adb.restarts, [["control", "-v", "0", "restart"]])
        self.assertTrue(ctx.device_startup["offline_recovery_restart"])
        self.assertTrue(adb.online)
        self.assertTrue(any(c == ("connect", "127.0.0.1:16384") for c in adb.calls))
        self.assertGreaterEqual(FakeClock.now - 1000.0, 30.0)
        self.assertLess(FakeClock.now - 1000.0, 60.0, "自动恢复后不应盲等满180秒")
        ctx._verify_ready_resolution.assert_called_once()


if __name__ == "__main__":
    unittest.main()
