from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from pvz2.app import ROOT
from pvz2.mumu_discovery import resolve_mumu_paths
from pvz2.version import __version__


class ReleasePortabilityTest(unittest.TestCase):
    def test_release_config_uses_auto_discovery_and_appstore_wechat_login(self):
        with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        self.assertEqual(cfg["adb"]["path"], "auto")
        self.assertEqual(cfg["mumu"]["manager"], "auto")
        self.assertEqual(cfg["game"]["package"], "com.tencent.tmgp.pvz2hdtxyyb")
        self.assertEqual(cfg["game"]["login_mode"], "wechat")
        self.assertIn("login_taptap", cfg["coords"])
        self.assertIn("login_taptap", cfg["templates"])
        for key in ("login_qq", "login_wechat"):
            self.assertIn(key, cfg["coords"])
            self.assertIn(key, cfg["templates"])
        for key in ("yyb_start_btn", "yyb_qq_auth", "yyb_account_mismatch", "yyb_welcome"):
            self.assertIn(key, cfg["templates"])
        self.assertEqual(__version__, "3.4.2")
        icon = os.path.join(ROOT, "assets", "templates", "login_taptap.png")
        with Image.open(icon) as im:
            self.assertEqual(im.size, (240, 50))
        with Image.open(os.path.join(ROOT, "assets", "templates", "login_wechat.png")) as im:
            self.assertEqual(im.size, (245, 64))
        with Image.open(os.path.join(ROOT, "assets", "templates", "login_qq.png")) as im:
            self.assertEqual(im.size, (240, 64))
        # 真机原始登录画面样本在开发机上；CI/克隆包没有私人根目录样本时跳过视觉分数断言。
        sample = os.path.join(ROOT, "shot_launch2.png")
        if os.path.isfile(sample):
            from pvz2.states import classify
            from pvz2.vision import Matcher, load_rgb, rgb_to_gray
            rgb = load_rgb(sample)
            matcher = Matcher(os.path.join(ROOT, "assets", "templates"), cfg["templates"])
            state, score = classify(matcher, rgb_to_gray(rgb), cfg["thresholds"]["match"], rgb=rgb)
            self.assertEqual(state, "login")
            self.assertGreater(score, 0.95)
            self.assertGreater(matcher.match(rgb_to_gray(rgb), "login_taptap")[0], 0.9)

    def test_resolve_paths_from_discovered_manager_without_touching_other_config(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "MuMuPlayer" / "nx_main"
            root.mkdir(parents=True)
            manager = root / "MuMuManager.exe"
            adb = root / "adb.exe"
            main = root / "MuMuNxMain.exe"
            for p in (manager, adb, main):
                p.write_bytes(b"stub")
            cfg = {"adb": {"path": "auto", "serial": "127.0.0.1:16384"},
                   "mumu": {"manager": "auto", "index": 0}}
            found = resolve_mumu_paths(cfg, discover=lambda: manager)
            self.assertEqual(found["manager"], str(manager))
            self.assertEqual(cfg["mumu"]["manager"], str(manager))
            self.assertEqual(cfg["adb"]["path"], str(adb))
            self.assertEqual(cfg["mumu"]["main_exe"], str(main))
            self.assertEqual(cfg["adb"]["serial"], "127.0.0.1:16384")
            self.assertEqual(cfg["mumu"]["index"], 0)

    def test_explicit_existing_manager_wins_over_discovery(self):
        with tempfile.TemporaryDirectory() as td:
            manager = Path(td) / "MuMuManager.exe"
            manager.write_bytes(b"stub")
            cfg = {"adb": {"path": "auto", "serial": "127.0.0.1:16416"},
                   "mumu": {"manager": str(manager)}}
            called = []
            found = resolve_mumu_paths(cfg, discover=lambda: called.append(1))
            self.assertEqual(found["manager"], str(manager))
            self.assertEqual(cfg["adb"]["serial"], "127.0.0.1:16416")
            self.assertEqual(called, [])

    def test_missing_manager_returns_none_and_keeps_auto(self):
        cfg = {"adb": {"path": "auto"}, "mumu": {"manager": "auto"}}
        self.assertIsNone(resolve_mumu_paths(cfg, discover=lambda: None))
        self.assertEqual(cfg["mumu"]["manager"], "auto")

    def test_explicit_custom_adb_path_is_preserved(self):
        with tempfile.TemporaryDirectory() as td:
            manager = Path(td) / "MuMuManager.exe"
            manager.write_bytes(b"stub")
            adb = Path(td) / "custom_adb.exe"
            adb.write_bytes(b"stub")
            cfg = {"adb": {"path": str(adb), "serial": "127.0.0.1:16384"},
                   "mumu": {"manager": str(manager)}}
            resolve_mumu_paths(cfg)
            self.assertEqual(cfg["adb"]["path"], str(adb))


if __name__ == "__main__":
    unittest.main()
