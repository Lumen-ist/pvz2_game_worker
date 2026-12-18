from __future__ import annotations

import json
import os
import unittest

from PIL import Image

from pvz2.adventure.executor import dialog_buttons
from pvz2.adventure.vision import merge_pages, parse_page
from pvz2.vision import Matcher, load_rgb, rgb_to_gray

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CAP = os.path.join(ROOT, "refs", "adventure", "captured_20261216")


class AdventureVisionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "config.json"), encoding="utf-8-sig") as f:
            cls.cfg = json.load(f)
        with open(os.path.join(ROOT, "data", "adventure_catalog.json"), encoding="utf-8") as f:
            cls.catalog = json.load(f)
        cls.matcher = Matcher(os.path.join(ROOT, "assets", "templates"), cls.cfg["templates"])

    def test_catalog_complete_40_items_18_worlds_9_tabs(self):
        self.assertEqual(len(self.catalog["items"]), 40)
        self.assertEqual(len(self.catalog["worlds"]), 18)
        self.assertEqual(len(self.catalog["tabs"]), 9)
        self.assertEqual([x["ordinal"] for x in self.catalog["items"]], list(range(1, 41)))
        self.assertEqual([x["id"] for x in self.catalog["items"]], [f"adv-{i:03d}" for i in range(1, 41)])
        self.assertEqual(len({x["id"] for x in self.catalog["items"]}), 40)

    def test_icons_40_real_crops_for_all_plants(self):
        have_icon = [x for x in self.catalog["items"] if x.get("icon")]
        self.assertEqual(len(have_icon), 40)
        self.assertEqual(sum(1 for x in self.catalog["items"] if not x.get("icon")), 0)
        for item in have_icon:
            path = os.path.join(ROOT, item["icon"])
            self.assertTrue(os.path.isfile(path), path)
            with Image.open(path) as im:
                self.assertEqual(im.size, (84, 76))
        # initial 保留历史公开状态；新 Store 使用当前实机观测（全部解锁）。
        self.assertEqual({x["initial"]["status"] for x in self.catalog["items"]}, {"available", "exhausted", "locked"})
        self.assertTrue(all(x["current_observation"]["status"] == "available" for x in self.catalog["items"]))

    def test_roster_40_real_names_and_released_observation(self):
        names = [x["name"] for x in self.catalog["items"]]
        self.assertEqual(len(set(names)), 40)
        self.assertTrue(all(x.get("name_confirmed_at") == "2026-12-17" for x in self.catalog["items"]))
        by = {x["ordinal"]: x for x in self.catalog["items"]}
        expected = {
            1: "豌豆射手", 6: "弹簧豆", 9: "闪电芦苇", 10: "火葫芦", 19: "火焰豌豆射手",
            20: "旋转芜菁", 21: "旋涡枇杷", 22: "电离红掌", 31: "番莲工程师", 36: "千金藤",
            37: "海蘑菇", 38: "噗噗鱼藤", 39: "宇宙豌豆射手", 40: "重力树",
        }
        for ordinal, name in expected.items():
            self.assertEqual(by[ordinal]["name"], name)
        self.assertEqual([by[i]["name"] for i in (22,23,24,25,26)], ["电离红掌", "红针花", "波罗蜜", "潜伏芹菜", "复活萝卜"])
        moon = [(x["id"], x["world_slot"], x["name"], x["stage"], x["duration"], x["current_observation"]["remaining_attempts"])
                for x in self.catalog["items"] if x["world_id"] == "moon"]
        self.assertEqual(moon, [("adv-039", 1, "宇宙豌豆射手", "第3天", "08:00:00", 2),
                                ("adv-040", 2, "重力树", "第8天", "02:00:00", 5)])
        self.assertEqual([x["id"] for x in self.catalog["items"] if x["world_id"] == "undersea"], ["adv-037", "adv-038"])
        self.assertEqual(by[9]["title"], "狂野西部-第10天")
        self.assertEqual(by[21]["title"], "天空之城-第7天")
        self.assertEqual(by[22]["title"], "天空之城-第9天")

    def test_all_18_real_pages_match_catalog(self):
        for tab in range(1, 10):
            items = [x for x in self.catalog["items"] if x["tab"] == tab]
            obs = []
            for page in ("top", "bottom"):
                rgb = load_rgb(os.path.join(CAP, f"{tab:02d}_{page}.png"))
                obs.append(parse_page(rgb, self.matcher, 0.75))
            merged = merge_pages(obs[0], obs[1], len(items))
            got = [r.status for r in merged]
            want = [x["initial"]["status"] for x in items]
            self.assertEqual(got, want, f"tab {tab}")
            # 2026-12-18新增：次数也从同一行实屏数字回读。2026-12-16全部参考页中
            # 可开始/探险中/待领取的36项应对应名录初始次数，且不允许把未读清的当0。
            for item, row in zip(items, merged):
                if row.status in ("available", "exploring", "completed"):
                    self.assertEqual(row.remaining_attempts, item["initial"].get("attempts"),
                                     (tab, item["id"], item["name"], row.status, row.evidence.get("remaining_attempts_ocr")))
                    self.assertIsNotNone(row.evidence.get("remaining_attempts_ocr"))

    def test_historical_exploring_completed_locked_exhausted(self):
        expected = {
            "adv_panel.png": ["available", "exploring", "exploring"],
            "adv_w4.png": ["available", "completed", "available"],
            "adv_s1.png": ["locked", "exhausted", "available"],
            "adv_a0.png": ["available", "available", "available"],
        }
        for name, want in expected.items():
            rgb = load_rgb(os.path.join(ROOT, "refs", name))
            got = [r.status for r in parse_page(rgb, self.matcher, 0.75).rows]
            self.assertEqual(got, want, name)

    def test_dialog_button_colour_gate(self):
        before = load_rgb(os.path.join(ROOT, "refs", "adventure", "dialog_before_auto.png"))
        after = load_rgb(os.path.join(ROOT, "refs", "adventure", "dialog_after_auto.png"))
        sb, sa = dialog_buttons(before), dialog_buttons(after)
        self.assertGreater(sb["auto"]["purple_fraction"], 0.4)
        self.assertLess(sb["go"]["purple_fraction"], 0.05)
        self.assertLess(sa["auto"]["purple_fraction"], 0.05)
        self.assertGreater(sa["go"]["purple_fraction"], 0.4)
        # 历史实际成功截图也必须是自动灰、开始紫。
        verified = load_rgb(os.path.join(ROOT, "refs", "adventure", "dialog_confirmed_20261216.png"))
        sv = dialog_buttons(verified)
        self.assertLess(sv["auto"]["purple_fraction"], 0.15)
        self.assertGreater(sv["go"]["purple_fraction"], 0.4)

    def test_real_started_exploration_screenshot(self):
        rgb = load_rgb(os.path.join(ROOT, "refs", "adventure", "exploring_verified_20261216.png"))
        page = parse_page(rgb, self.matcher, 0.75)
        self.assertEqual([r.status for r in page.rows], ["available", "exploring", "available"])

    def test_merge_counts(self):
        from pvz2.adventure.vision import PageObservation, RowObservation
        top = PageObservation([RowObservation(i, "available") for i in range(3)])
        bottom = PageObservation([RowObservation(i, "available") for i in range(3)])
        self.assertEqual(len(merge_pages(top, bottom, 3)), 3)
        self.assertEqual(len(merge_pages(top, bottom, 4)), 4)
        self.assertEqual(len(merge_pages(top, bottom, 5)), 5)
        self.assertEqual(len(merge_pages(top, bottom, 6)), 6)


if __name__ == "__main__":
    unittest.main()
