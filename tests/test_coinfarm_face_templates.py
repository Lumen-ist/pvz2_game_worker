from __future__ import annotations

import os
import unittest

import cv2
import numpy as np
from PIL import Image

from pvz2.coinfarm.vision import CoinfarmVision, DECK_BOXES
from pvz2.vision import load_rgb

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REF = os.path.join(ROOT, "refs", "coinfarm")
FIX = os.path.join(ROOT, "tests", "fixtures")


def ref(name):
    return load_rgb(os.path.join(REF, name))


class FaceOnlyTemplateTest(unittest.TestCase):
    """不同账号的植物阶数/阳光费用不同，不能把右侧数字徽记当作植物身份。"""

    @classmethod
    def setUpClass(cls):
        cls.v = CoinfarmVision()

    def test_all_identity_templates_exclude_right_badge_and_cost_columns(self):
        # 原模板分别宽 118/100/118 与 176，包含了阶数盾牌及全部/部分费用数字。
        self.assertEqual(self.v.seed_templates["original"].shape[1::-1], (78, 66))
        self.assertEqual(self.v.seed_templates["imitater"].shape[1::-1], (80, 67))
        self.assertEqual(self.v.seed_templates["radish"].shape[1::-1], (76, 69))
        self.assertEqual(self.v.templates["deck_slot1_original_sunflower"].shape, (111, 76))
        self.assertEqual(self.v.templates["deck_slot2_imitater_sunflower"].shape, (110, 76))
        self.assertEqual(self.v.templates["deck_slot3_white_radish"].shape, (104, 76))

    def test_other_account_real_screenshot_with_different_level_and_sun_cost_matches(self):
        # 用户反馈截图：原始向日葵费用75（模板来源账号65）、变身茄子0、白萝卜19（来源账号50）。
        # 图标阶数/费用不同，但植物脸部主体相同；新模板全部命中，旧整卡模板在这张图上全部失败。
        path = os.path.join(FIX, "coinfarm_other_account_left.jpg")
        rgb = np.array(Image.open(path).convert("RGB"))
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        for key, template_name, roi_box, threshold in (
            ("original", "deck_slot1_original_sunflower", (0, 60, 200, 240), 0.90),
            ("imitater", "deck_slot2_imitater_sunflower", (0, 190, 200, 320), 0.82),
            ("radish", "deck_slot3_white_radish", (0, 280, 200, 460), 0.88),
        ):
            x0, y0, x1, y1 = roi_box
            score = float(cv2.matchTemplate(gray[y0:y1, x0:x1], self.v.templates[template_name],
                                            cv2.TM_CCOEFF_NORMED).max())
            self.assertGreaterEqual(score, threshold, (key, score))
            # 这个分数来自脸部区域而不是数字；脸模板宽度明显小于整卡176。
            self.assertLess(self.v.templates[template_name].shape[1], 100)

        self.assertGreaterEqual(self.v.find_seed_card(ref("50_seed_scroll_05.png"), "radish")[0], 0.95)

    def test_reads_sun_cost_from_sunflower_card_instead_of_assuming_65(self):
        rgb = ref("59_seed_scroll_14.png")
        score, _, box = self.v.find_seed_card(rgb, "original")
        self.assertGreater(score, 0.95)
        self.assertEqual(self.v.read_seed_cost(rgb, box), 65)
        self.assertEqual(self.v.read_deck_sunflower_cost(ref("76_deck_filled_new.png")), 65)
        # 原始向日葵脸部模板不再夹带右侧费用数字：宽度必须止于OCR区域之前。
        self.assertEqual(box["width"], 78)
        self.assertEqual(box["left"] + box["width"], 868)

    def test_seed_matching_ignores_changed_badge_and_cost_pixels_on_real_frames(self):
        # 在真实命中帧上，把右侧原来的阶数/费用/禁用徽记列整片改成随机噪声；
        # 新模板只覆盖左侧植物本体，分数应完全不变。
        rng = np.random.default_rng(20261230)
        for name, frame in (
            ("original", "59_seed_scroll_14.png"),
            ("imitater", "48_seed_scroll_03.png"),
            ("radish", "50_seed_scroll_05.png"),
        ):
            rgb = ref(frame)
            before, before_center, before_box = self.v.find_seed_card(rgb, name)
            self.assertGreaterEqual(before, 0.95, (name, before))
            mutated = rgb.copy()
            x0 = before_box["left"] + before_box["width"]
            y0, y1 = before_box["top"], before_box["top"] + before_box["height"]
            mutated[y0:y1, x0:x0 + 26] = rng.integers(0, 256, (y1 - y0, 26, 3), dtype=np.uint8)
            after, after_center, _ = self.v.find_seed_card(mutated, name)
            self.assertAlmostEqual(after, before, places=6, msg=name)
            self.assertEqual(after_center, before_center, name)

    def test_deck_scoring_ignores_right_level_and_cost_pixels_on_real_frame(self):
        rgb = ref("20_setup_ready.png")
        before = self.v.deck_scores(rgb)
        self.assertGreaterEqual(before["original_sunflower"], 0.90)
        self.assertGreaterEqual(before["imitater_sunflower"], 0.82)
        self.assertGreaterEqual(before["white_radish"], 0.88)
        rng = np.random.default_rng(20261230)
        mutated = rgb.copy()
        for x0, y0, x1, y1 in DECK_BOXES.values():
            # 新模板在原 ROI 的 x=44..119；120 之后是阶数/阳光数字，全部破坏也不影响。
            mutated[y0:y1, x0 + 120:x1] = rng.integers(0, 256, (y1 - y0, x1 - x0 - 120, 3), dtype=np.uint8)
        after = self.v.deck_scores(mutated)
        for key in before:
            # OpenCV 的归一化浮点累计可能有 1e-6 级舍入差；若模板仍含右侧数字会出现数量级更大的下降。
            self.assertAlmostEqual(after[key], before[key], delta=1e-5, msg=key)

    def test_empty_deck_and_live_same_account_face_scores_stay_high(self):
        empty = self.v.deck_scores(ref("43_cleared_stable.png"))
        self.assertTrue(all(score < 0.2 for score in empty.values()), empty)
        rgb = ref("76_deck_filled_new.png")
        scores = self.v.deck_scores(rgb)
        self.assertGreaterEqual(scores["original_sunflower"], 0.95)
        self.assertGreaterEqual(scores["imitater_sunflower"], 0.95)
        self.assertGreaterEqual(scores["white_radish"], 0.95)


if __name__ == "__main__":
    unittest.main()
