from __future__ import annotations

import json
import os
import types
import unittest
from unittest import mock

import numpy as np

from pvz2.coinfarm.controller import CoinfarmController, SeedNotFoundError
from pvz2.coinfarm.vision import CoinfarmVision

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COLUMNS = [292, 482, 662, 831, 1017]


class FakeSeedWorld:
    """模拟可滚动的植物列表：窗口完整显示两行，五列；快滚一次跨两行。"""

    def __init__(self, total_rows, cards):
        self.total_rows = total_rows
        self.max_pos = max(0, total_rows - 2)
        self.pos = 0
        self.cards = cards  # name -> (absolute_row, column 1..5)
        self.scroll_log = []

    def frame(self):
        rgb = np.zeros((1080, 1920), dtype=np.uint8)
        # 让网格 ROI 的像素差真实反映滚动位置；同位置两帧完全相同。
        rgb[600:930, 220:1120] = (self.pos + 1) * 5
        return rgb

    def scroll(self, direction, fast=False):
        old = self.pos
        step = (2 if fast else 1) * (1 if direction == "forward" else -1)
        self.pos = max(0, min(self.max_pos, self.pos + step))
        self.scroll_log.append((direction, bool(fast), old, self.pos))

    def find_seed_card(self, rgb, name):
        found = self.cards.get(name)
        if found is not None:
            abs_row, col = found
            view_row = abs_row - self.pos
            if 1 <= view_row <= 2:
                x = COLUMNS[col - 1]
                y = 660 + (view_row - 1) * 156
                w, h = 118, 66
                return 0.97, (x, y), {"left": x - w // 2, "top": y - h // 2, "width": w, "height": h}
        return 0.12, (0, 0), {"left": 0, "top": 0, "width": 100, "height": 60}

    def deck_filled_count(self, rgb):
        return self.count

    def deck_scores(self, rgb):
        return {"original_sunflower": 0.1, "imitater_sunflower": 0.1, "white_radish": 0.1}


class SeedSelectionResilienceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
            cls.cfg = json.load(f)

    def make_controller(self, total_rows, cards):
        world = FakeSeedWorld(total_rows, cards)
        world.count = 0
        events, saved, logs = [], [], []
        ctx = types.SimpleNamespace(log=lambda message: None, save_shot=lambda tag: tag + ".png")
        c = CoinfarmController(ctx, self.cfg, log=lambda message, **kw: logs.append(message))
        c.vision = world
        c.frame = world.frame
        c._seed_scroll = world.scroll
        c._save = lambda tag: (saved.append(tag), tag)[1]
        c._verify_deck = lambda rgb: events.append(("verified",))

        def choose(name, rgb, center, score, step, expected_count):
            events.append(("choose", name, int(step), tuple(center)))
            world.count = expected_count
            return rgb

        def tap(x, y, why=""):
            events.append(("tap", x, y, why))
            if why.startswith("自动选择补位"):
                world.count += 1
            elif why.startswith("清空"):
                world.count = 0

        c._click_seed_and_confirm = choose
        c._tap = tap
        return c, world, events, saved, logs

    def test_opportunistic_radish_is_located_during_other_scans_then_revisited(self):
        # 原始向日葵第8行第4列；途中先看到第3行第5列的变身茄子、第6行第2列的白萝卜。
        c, world, events, saved, logs = self.make_controller(14, {
            "original": (8, 4), "imitater": (3, 5), "radish": (6, 2),
        })
        with mock.patch("pvz2.coinfarm.controller.time.sleep", lambda _: None):
            rgb, info = c._ensure_seed_lineup(object())
        self.assertTrue(info["prepared"])
        choices = [e for e in events if e[0] == "choose"]
        self.assertEqual([(e[1], e[2]) for e in choices],
                         [("original", 6), ("imitater", 2), ("radish", 4)])
        # 找到白萝卜时回访的是途中真正看到的那张卡的位置/列。
        self.assertEqual(choices[2][3], (COLUMNS[1], 816))
        self.assertFalse(any(fast for _, fast, _, _ in world.scroll_log),
                         "记录有效时必须直接按位置回访，不应重新从顶端快扫")
        self.assertIn("约第6行第2列", "\n".join(logs))
        radish_sightings = info["sightings"]["radish"]
        self.assertEqual({(s["row"], s["col"]) for s in radish_sightings}, {(6, 2)})
        self.assertEqual({s["scroll_pos"] for s in radish_sightings}, {4, 5})
        self.assertIn("coinfarm_lineup_radish_selected", saved)

    def test_many_plants_beyond_24_rows_uses_bounded_fast_sweep_until_bottom_finds_radish(self):
        # 目标全部超过旧的24步上限。白萝卜在原始向日葵/变身茄子阶段尚未进入视野。
        c, world, events, saved, logs = self.make_controller(45, {
            "original": (30, 1), "imitater": (35, 5), "radish": (42, 3),
        })
        with mock.patch("pvz2.coinfarm.controller.time.sleep", lambda _: None):
            rgb, info = c._ensure_seed_lineup(object())
        self.assertTrue(info["prepared"])
        choices = {e[1]: e for e in events if e[0] == "choose"}
        self.assertEqual(choices["original"][2], 28, "原始向日葵超过旧24步上限仍应找到")
        self.assertEqual(choices["imitater"][2], 33, "变身茄子应继续向下找而非只反向24步")
        self.assertEqual(choices["radish"][3], (COLUMNS[2], 816), "快扫找到的应是真正可见的第42行第3列白萝卜")
        fast_moves = [m for m in world.scroll_log if m[1]]
        self.assertTrue(fast_moves, "没有提前看到白萝卜时应使用受限快扫兜底")
        self.assertTrue(any(m[0] == "reverse" and not m[1] for m in world.scroll_log),
                        "快扫前应先回退到列表顶端")
        self.assertGreater(fast_moves[-1][3], 38, "应至少滚到能看见第42行的位置才找到")
        self.assertTrue(info["sightings"]["radish"], "快扫结果应保留在诊断数据中")

    def test_failed_recorded_seek_falls_back_to_top_fast_scan(self):
        c, world, events, saved, logs = self.make_controller(14, {
            "original": (8, 4), "imitater": (3, 5), "radish": (6, 2),
        })
        real_seek = c._seed_seek_recorded

        def flaky_seek(rgb, name, sightings, progress):
            if name == "radish":
                return rgb, None  # 模拟记录位置因界面滚动惯性没有追到目标
            return real_seek(rgb, name, sightings, progress)

        c._seed_seek_recorded = flaky_seek
        with mock.patch("pvz2.coinfarm.controller.time.sleep", lambda _: None):
            rgb, info = c._ensure_seed_lineup(object())
        self.assertTrue(info["prepared"])
        radish_choice = next(e for e in events if e[0] == "choose" and e[1] == "radish")
        self.assertEqual(radish_choice[3], (COLUMNS[1], 816))
        self.assertTrue(any(fast for _, fast, _, _ in world.scroll_log),
                        "有旧记录但回访失败时也必须回顶快扫兜底")
        self.assertIn("快扫", "\n".join(logs))

    def test_absent_radish_only_fails_after_visual_bottom_then_returns_main_world(self):
        c, world, events, saved, logs = self.make_controller(12, {"original": (2, 1), "imitater": (3, 5)})
        exited = []
        c._exit_to_map = lambda: exited.append(True) or {"map_score": 0.99}
        with mock.patch("pvz2.coinfarm.controller.time.sleep", lambda _: None):
            with self.assertRaises(SeedNotFoundError) as got:
                c._ensure_seed_lineup(object())
        message = str(got.exception)
        self.assertIn("已滚动到选卡列表底部仍未识别到白萝卜", message)
        self.assertIn("已自动返回功夫世界主地图", message)
        self.assertEqual(exited, [True], "列表到底仍没有白萝卜时必须调用安全返回主世界")
        self.assertIn("coinfarm_seed_radish_not_found", saved)
        self.assertFalse(c._stop_checks_suspended, "异常收尾后必须恢复停止检查标志")
        fast_moves = [m for m in world.scroll_log if m[1]]
        self.assertTrue(fast_moves and all(m[3] == world.max_pos for m in fast_moves[-2:]),
                        "必须确认已到列表底部，不能还没到底就报错")
        self.assertIn("已确认返回主世界地图", "\n".join(logs))

    def test_real_vision_template_stays_below_negative_threshold_for_other_cards(self):
        # 防止新逻辑顺路调用时把其它植物误当成白萝卜；保持现有真实模板阈值的约束。
        vision = CoinfarmVision()
        with open(os.path.join(ROOT, "refs", "coinfarm", "59_seed_scroll_14.png"), "rb") as f:
            from PIL import Image
            rgb = np.array(Image.open(f).convert("RGB"))
        score, _, _ = vision.find_seed_card(rgb, "radish")
        self.assertLess(score, 0.88)

    def test_historical_adjacent_scroll_frames_map_to_same_global_rows_and_columns(self):
        # 历史录屏的相邻两帧：内容向上移一行，行号应减1；加上“从顶端累计的滚动位置”后是同一行。
        c = self.make_controller(2, {})[0]
        from PIL import Image

        vision = CoinfarmVision()
        samples = [
            # name, 前一帧, 后一帧, 目标列
            ("radish", "50_seed_scroll_05.png", "51_seed_scroll_06.png", 1),
            ("imitater", "48_seed_scroll_03.png", "49_seed_scroll_04.png", 2),
            ("original", "59_seed_scroll_14.png", "60_seed_scroll_15.png", 4),
        ]
        for name, before, after, want_col in samples:
            rows = []
            for pos, fname in enumerate((before, after)):
                with open(os.path.join(ROOT, "refs", "coinfarm", fname), "rb") as f:
                    rgb = np.array(Image.open(f).convert("RGB"))
                score, center, box = vision.find_seed_card(rgb, name)
                # frame60 的原始向日葵已在画面顶部被裁切，实际不会被当作“完整可见”；
                # 这里只验证原始检测框中心的网格标定，因此不要求所有历史帧都过选择阈值。
                self.assertGreater(score, 0.5, fname)
                row, col = c._seed_grid_position({"center": center})
                self.assertEqual(col, want_col, fname)
                rows.append(pos + row)
            self.assertEqual(len(set(rows)), 1, (name, rows))
            self.assertEqual(rows[0], 2, (name, rows))


if __name__ == "__main__":
    unittest.main()
