from __future__ import annotations

import copy
import json
import os
import unittest
from unittest import mock

from pvz2.errors import StepError
from pvz2.login_methods import (
    DEFAULT_LOGIN_MODE,
    LoginMethodError,
    describe_login_methods,
    require_login_method,
    resolve_login_mode,
)
from pvz2.modules.open_game import OpenGame
from tests.test_startup_speed import FakeClock, FakeOpenCtx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def real_config() -> dict:
    with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
        return json.load(f)


class LoginMethodRegistryTest(unittest.TestCase):
    def test_appstore_wechat_is_default_and_qq_is_verified_scan_mode(self):
        cfg = real_config()
        self.assertEqual(cfg["game"]["login_mode"], "wechat")
        self.assertEqual(cfg["game"]["package"], "com.tencent.tmgp.pvz2hdtxyyb")
        info = describe_login_methods(cfg)
        self.assertEqual(info["login_mode"], "wechat")
        self.assertEqual(info["default_login_mode"], DEFAULT_LOGIN_MODE)
        self.assertIsNone(info["error"])
        self.assertEqual([m["id"] for m in info["methods"]], ["wechat", "qq", "official", "taptap"])
        wechat, qq, official, taptap = info["methods"]
        self.assertEqual((wechat["label"], wechat["status"]), ("微信登录", "verified"))
        self.assertTrue(wechat["verified"] and wechat["available"] and wechat["recommended"])
        self.assertEqual(wechat["package"], "com.tencent.tmgp.pvz2hdtxyyb")
        self.assertEqual((qq["label"], qq["status"]), ("QQ 登录", "verified"))
        self.assertTrue(qq["verified"] and qq["available"])
        self.assertFalse(qq["recommended"])
        self.assertIn("扫码", qq["note"])
        self.assertEqual((official["label"], official["status"]), ("官方登录", "verified"))
        self.assertTrue(official["verified"] and official["available"])
        self.assertFalse(official["recommended"])
        self.assertEqual(official["package"], "com.popcap.pvz2cthdbk")
        self.assertEqual((taptap["label"], taptap["status"]), ("TapTap 登录", "unverified"))
        self.assertTrue(taptap["available"])
        self.assertFalse(taptap["verified"])
        self.assertFalse(taptap["recommended"])

    def test_resolve_normalizes_ids_and_rejects_unknown_before_any_click(self):
        cfg = real_config()
        self.assertEqual(resolve_login_mode(cfg).id, "wechat")
        self.assertEqual(resolve_login_mode(cfg, " TapTap ").id, "taptap")
        self.assertEqual(resolve_login_mode(cfg, "OFFICIAL").id, "official")
        self.assertEqual(resolve_login_mode(cfg, " QQ ").id, "qq")
        self.assertEqual(resolve_login_mode(cfg, "WECHAT").id, "wechat")
        self.assertEqual(resolve_login_mode(cfg, None).id, "wechat")
        self.assertEqual(resolve_login_mode(cfg, "").id, "wechat")
        for bad in ("游客", "weixin", "qzone", 1, True):
            with self.assertRaises(LoginMethodError):
                resolve_login_mode(cfg, bad)

    def test_missing_coord_or_template_marks_method_unavailable(self):
        cfg = real_config()
        broken = copy.deepcopy(cfg)
        del broken["coords"]["login_taptap"]
        info = describe_login_methods(broken, "taptap")
        taptap = next(m for m in info["methods"] if m["id"] == "taptap")
        self.assertFalse(taptap["available"])
        self.assertIn("coords.login_taptap", taptap["unavailable_reason"])
        self.assertIn("不可用", info["error"])
        with self.assertRaises(LoginMethodError):
            require_login_method(broken, "taptap")
        self.assertEqual(require_login_method(broken, "official").id, "official")
        # 只缺模板也必须不可用，不能退化成盲点坐标。
        broken = copy.deepcopy(cfg)
        del broken["templates"]["login_taptap"]
        with self.assertRaises(LoginMethodError):
            require_login_method(broken, "taptap")

    def test_invalid_config_default_is_reported_without_crashing_overview_data(self):
        cfg = real_config()
        cfg["game"]["login_mode"] = "not-a-login-mode"
        info = describe_login_methods(cfg)
        self.assertIsNone(info["login_mode"])
        self.assertIn("不支持的登录方式", info["error"])


class OpenGameLoginSelectionTest(unittest.TestCase):
    def test_selected_mode_only_clicks_its_own_configured_button(self):
        cfg = real_config()
        for mode, expected_key in (
            ("official", "login_official"), ("taptap", "login_taptap"),
            ("wechat", "login_wechat"), ("qq", "login_qq"),
        ):
            ctx = FakeOpenCtx()
            ctx.cfg = copy.deepcopy(cfg)
            ctx.cfg["game"]["login_mode"] = mode
            ctx.timing = {"deadline": 240, "poll": 1.0, "quiet_seconds": 18}
            FakeClock.now = 100.0
            seq = ["login", "login", "title", "title"]

            def fake_classify(matcher, gray, threshold, rgb=None, evidence=None):
                return (seq.pop(0) if seq else "home"), 0.99

            with mock.patch("pvz2.modules.open_game.time", FakeClock), \
                    mock.patch("pvz2.modules.open_game.classify", side_effect=fake_classify):
                ok = OpenGame(ctx)._reach_home()
            self.assertTrue(ok)
            self.assertEqual(ctx.taps, [expected_key, "start_game"])

    def test_missing_selected_login_template_stops_without_tapping_the_other_button(self):
        ctx = FakeOpenCtx()
        ctx.cfg["game"] = {"login_mode": "official"}
        ctx.cfg["coords"] = {"login_official": [843, 901], "login_taptap": [1114, 907]}
        ctx.cfg["templates"] = {"login_btn": {"file": "login_btn.png"}, "login_taptap": {"file": "login_taptap.png"}}
        ctx.threshold = 0.75
        ctx.matcher = mock.Mock()
        # 当前页只识别到 TapTap 按钮，本次选的官方登录按钮没有出现。
        ctx.matcher.match.side_effect = lambda gray, name: (0.2 if name == "login_btn" else 0.96, None)
        ctx.save_shot = lambda tag: tag + ".png"
        FakeClock.now = 500.0
        with mock.patch("pvz2.modules.open_game.time", FakeClock), \
                mock.patch("pvz2.modules.open_game.classify", return_value=("login", 0.96)):
            with self.assertRaises(StepError) as cm:
                OpenGame(ctx)._reach_home()
        self.assertIn("没有识别到所选登录方式【官方登录】的按钮", str(cm.exception))
        self.assertIn("未改点其他登录方式", str(cm.exception))
        self.assertEqual(ctx.taps, [], "绝不能把一个登录方式的坐标当成另一个方式的兜底")

    def test_invalid_mode_stops_before_clicking(self):
        ctx = FakeOpenCtx()
        ctx.cfg["game"] = {"login_mode": "not-a-login-mode"}
        with self.assertRaises(StepError) as cm:
            OpenGame(ctx)._reach_home()
        self.assertIn("不支持的登录方式", str(cm.exception))
        self.assertEqual(ctx.taps, [])


if __name__ == "__main__":
    unittest.main()
