from __future__ import annotations

import json
import os
import shutil
import tempfile
import types
import unittest
from unittest import mock

import numpy as np

from pvz2.modules.open_game import OpenGame
from pvz2.app import AppService
from pvz2.states import classify
from pvz2.vision import Matcher, load_rgb, rgb_to_gray

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "tests", "fixtures")


def fixture(name):
    return load_rgb(os.path.join(FIX, name))


class FakeClock:
    now = 1000.0

    @classmethod
    def monotonic(cls):
        return cls.now

    @classmethod
    def sleep(cls, seconds):
        cls.now += float(seconds)


class ReplayOpenCtx:
    def __init__(self, login_mode="wechat"):
        with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
            real = json.load(f)
        self.cfg = {
            "game": {"login_mode": login_mode, "package": real["game"]["package"]},
            "open_game": {**real["open_game"], "poll_seconds": 0.05, "action_settle_seconds": 0.01,
                          "action_retry_seconds": 0.2, "qq_auth_timeout_seconds": 1.0},
            "popup_guard": real["popup_guard"],
            "screen": real["screen"],
        }
        self.timing = {"deadline": 10, "poll": 0.05, "quiet_seconds": 0.1}
        self.gray = np.zeros((1080, 1920), dtype=np.float32)
        self.rgb = lambda: None
        self.matcher = None
        self.threshold = 0.75
        self.taps = []
        self.clicks = 0
        self.logs = []
        self.should_stop = lambda: False

    def frame(self, force=False):
        FakeClock.now += 0.05
        return self.gray

    def check_resolution(self, gray):
        pass

    def tap_key(self, key, why):
        self.taps.append(key)
        self.clicks += 1
        return True

    def log(self, message):
        self.logs.append(message)

    def save_shot(self, tag):
        return tag + ".png"


class AppstoreRealFrameClassificationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
            cls.cfg = json.load(f)
        cls.matcher = Matcher(os.path.join(ROOT, "assets", "templates"), cls.cfg["templates"])

    def state(self, name):
        rgb = fixture(name)
        return classify(self.matcher, rgb_to_gray(rgb), self.cfg["thresholds"]["match"], rgb=rgb)

    def test_login_page_has_both_new_methods_and_old_methods_do_not_match(self):
        state, score = self.state("yyb_login.png")
        self.assertEqual(state, "login")
        self.assertGreater(score, 0.75)
        gray = rgb_to_gray(fixture("yyb_login.png"))
        self.assertGreater(self.matcher.match(gray, "login_wechat")[0], 0.75)
        self.assertGreater(self.matcher.match(gray, "login_qq")[0], 0.75)
        self.assertLess(self.matcher.match(gray, "login_btn")[0], 0.5)
        self.assertLess(self.matcher.match(gray, "login_taptap")[0], 0.5)

    def test_scan_mismatch_welcome_and_both_titles(self):
        expected = {
            "yyb_qq_auth.png": "qq_auth",
            "yyb_account_mismatch.png": "account_mismatch",
            "yyb_welcome.png": "welcome_account",
            "yyb_title_wechat.png": "title_yyb",
            "yyb_title_qq.png": "title_yyb",
        }
        for name, want in expected.items():
            state, score = self.state(name)
            self.assertEqual(state, want, (name, score))
            self.assertGreater(score, 0.85, name)

    def test_existing_legacy_title_still_uses_legacy_state(self):
        sample = os.path.join(ROOT, "shot_login1.png")
        if not os.path.isfile(sample):
            self.skipTest("本地旧官方登录标题样本不在克隆包中")
        rgb = load_rgb(sample)
        state, score = classify(self.matcher, rgb_to_gray(rgb), 0.75, rgb=rgb)
        self.assertEqual(state, "title")


class AppstoreOpenGameFlowTest(unittest.TestCase):
    def run_flow(self, mode, states):
        ctx = ReplayOpenCtx(mode)
        # 用可变队列，保证提前返回后还有剩帧也不会 StopIteration 干扰断言。
        states_list = list(states)

        def replay(matcher, gray, threshold, rgb=None, evidence=None):
            return (states_list.pop(0) if states_list else "unknown"), 0.99
        FakeClock.now = 1000.0
        with mock.patch("pvz2.modules.open_game.time", FakeClock), \
                mock.patch("pvz2.modules.open_game.classify", side_effect=replay):
            ok = OpenGame(ctx)._reach_home()
        return ok, ctx

    def test_wechat_clicks_selected_login_then_start_and_returns_after_leaving_title(self):
        ok, ctx = self.run_flow("wechat", ["login", "title_yyb", "unknown", "unknown"])
        self.assertTrue(ok)
        self.assertEqual(ctx.taps, ["login_wechat", "start_game"])
        self.assertTrue(any("应用宝渠道已完成登录" in m for m in ctx.logs), ctx.logs)

    def test_qq_waits_at_qr_then_confirms_switch_and_welcome_and_starts(self):
        ok, ctx = self.run_flow(
            "qq",
            ["login", "qq_auth", "qq_auth", "account_mismatch", "welcome_account",
             "title_yyb", "unknown", "unknown"],
        )
        self.assertTrue(ok)
        self.assertEqual(ctx.taps, ["login_qq", "account_mismatch_confirm", "welcome_confirm", "start_game"])
        logs = "\n".join(ctx.logs)
        self.assertIn("请用手机QQ扫描", logs)
        self.assertIn("当前账号跟本地账号不符", logs)
        self.assertIn("清除本地存档", logs)
        self.assertIn("新账号欢迎", logs)

    def test_qq_auth_timeout_reminds_owner_without_clicking_qr(self):
        ctx = ReplayOpenCtx("qq")
        ctx.cfg["open_game"]["qq_auth_timeout_seconds"] = 0.2
        states = ["login", "qq_auth", "qq_auth", "qq_auth", "qq_auth", "qq_auth"]
        FakeClock.now = 1000.0
        with mock.patch("pvz2.modules.open_game.time", FakeClock), \
                mock.patch("pvz2.modules.open_game.classify", side_effect=lambda *a, **k: (states.pop(0), 0.99)):
            with self.assertRaises(Exception) as got:
                OpenGame(ctx)._reach_home()
        self.assertIn("扫码授权超时", str(got.exception))
        self.assertEqual(ctx.taps, ["login_qq"], "扫码页绝不盲点二维码或其它坐标")

    def test_explicit_legacy_login_uses_legacy_package_without_mutating_runtime_default(self):
        tmp = tempfile.mkdtemp(prefix="login-channel-")
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        svc = AppService(db_path=os.path.join(tmp, "t.db"), start_worker=False, logger=lambda m: None)
        self.addCleanup(svc.close)
        self.assertEqual((svc.config["game"]["login_mode"], svc.config["game"]["package"]),
                         ("wechat", "com.tencent.tmgp.pvz2hdtxyyb"))
        seen = {}

        class DummyCtx:
            def __init__(self, cfg):
                self.cfg = cfg
                self.login_mode = None
                self.clicks = 0
                self.device_startup = {}
                self.open_game_metrics = {}
                self.should_stop = None

            def ensure_device(self):
                pass

        svc._make_ctx = lambda rt: DummyCtx(svc.config)

        class FakeOpen:
            def __init__(self, ctx):
                seen["ctx"] = ctx
                self.ctx = ctx

            def run(self):
                seen["package"] = self.ctx.cfg["game"]["package"]
                seen["activity"] = self.ctx.cfg["game"]["activity"]
                return True

        rt = types.SimpleNamespace(log=lambda *a, **k: None, progress=lambda *a, **k: None)
        with mock.patch("pvz2.modules.open_game.OpenGame", FakeOpen):
            result = svc._run_open_game({"id": "t1", "payload": {"login_mode": "official"}}, rt)
        self.assertEqual(result["login_mode"], "official")
        self.assertEqual(seen["package"], "com.popcap.pvz2cthdbk")
        self.assertEqual(seen["activity"], "com.talkweb.twOfflineSdk.activity.PermisionActivity")
        self.assertEqual((svc.config["game"]["login_mode"], svc.config["game"]["package"]),
                         ("wechat", "com.tencent.tmgp.pvz2hdtxyyb"),
                         "一次显式官方启动不能改动运行期默认的微信/应用宝渠道")


if __name__ == "__main__":
    unittest.main()
