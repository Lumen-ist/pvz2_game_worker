"""金币玩法的屏幕判定、金币计数 OCR（轻量模板，不调用外网）。"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ASSETS = os.path.join(ROOT, "assets", "coinfarm")

COUNTER_ROI = (1545, 992, 1725, 1045)
# 地图金币余额上千万后会变长，旧 ROI 会裁掉首尾数字；取金币图标与绿色加号之间的完整空白区。
MAP_BALANCE_ROI = (1550, 20, 1818, 70)
SUN_ROI = (55, 15, 190, 85)
IMITATER_CARD_ROI = (8, 232, 184, 342)
PLANT_CELLS = ((705, 235), (844, 235), (705, 395), (844, 395), (705, 555),
               (844, 555), (705, 715), (844, 715), (705, 875), (844, 875))
GALAXY_DOT_X0 = 595.6
GALAXY_DOT_STEP = 45.03
GALAXY_WORLD_COUNT = 18
GALAXY_DOT_Y = 1009
GALAXY_DOT_TOLERANCE = 8.0
# 锁定世界的挂锁在画面中央的固定覆盖层；用淡紫色实体面积判别，避免背景模板误匹配。
GALAXY_LOCK_ROI = (933, 596, 987, 670)
SEED_TEMPLATES = {
    "original": "seed_original_face",
    "imitater": "seed_imitater_face",
    "radish": "seed_radish_face",
}
DECK_BOXES = {
    "original_sunflower": (8, 115, 184, 226),
    "imitater_sunflower": (8, 232, 184, 342),
    "white_radish": (8, 352, 184, 456),
}


@dataclass
class CounterReading:
    present: bool
    value: int | None
    text: str
    fingerprint: str

    def as_dict(self) -> dict:
        return {"present": self.present, "value": self.value, "text": self.text, "fingerprint": self.fingerprint}


class CoinfarmVision:
    def __init__(self, asset_dir: str = ASSETS):
        self.asset_dir = asset_dir
        self.templates: dict[str, np.ndarray] = {}
        for fn in os.listdir(asset_dir):
            if fn.endswith(".png"):
                im = cv2.imdecode(np.fromfile(os.path.join(asset_dir, fn), dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
                self.templates[fn[:-4]] = im
        self.seed_templates: dict[str, np.ndarray] = {}
        for key, name in SEED_TEMPLATES.items():
            im = cv2.imdecode(np.fromfile(os.path.join(asset_dir, name + ".png"), dtype=np.uint8), cv2.IMREAD_COLOR)
            # cv2 解码是 BGR；控制器截图保持 PIL RGB，这里转成 RGB 做彩色模板匹配。
            self.seed_templates[key] = cv2.cvtColor(im, cv2.COLOR_BGR2RGB)
        digit_dir = os.path.join(asset_dir, "digits")
        self.digits: dict[str, np.ndarray] = {}
        if os.path.isdir(digit_dir):
            for fn in os.listdir(digit_dir):
                if fn.endswith(".png") and fn[:-4].isdigit():
                    arr = np.asarray(Image.open(os.path.join(digit_dir, fn)).convert("L")) > 127
                    self.digits[fn[:-4]] = arr

    @staticmethod
    def gray(rgb: np.ndarray) -> np.ndarray:
        return cv2.cvtColor(np.ascontiguousarray(rgb[..., :3]), cv2.COLOR_RGB2GRAY)

    def match(self, rgb: np.ndarray, name: str) -> tuple[float, tuple[int, int] | None]:
        """返回模板最高相关分与匹配框左上角（1920x1080 原图坐标）。"""
        tpl = self.templates.get(name)
        if tpl is None:
            raise KeyError(f"missing coinfarm template: {name}")
        gray = self.gray(rgb)
        if gray.shape[1] < tpl.shape[1] or gray.shape[0] < tpl.shape[0]:
            return -1.0, None
        res = cv2.matchTemplate(gray, tpl, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(res)
        return float(mx), (int(loc[0]), int(loc[1]))

    def map_node18(self, rgb: np.ndarray):
        score, loc = self.match(rgb, "map_node18")
        if loc is None:
            return score, None
        tpl = self.templates["map_node18"]
        # 热区是蓝色屋顶；模板框中心略偏字上方，按钮实际中心落在下方 dome。
        center = (loc[0] + tpl.shape[1] // 2, loc[1] + tpl.shape[0] // 2 + 28)
        return score, center

    def galaxy_kungfu(self, rgb: np.ndarray) -> tuple[float, tuple[int, int] | None]:
        score, loc = self.match(rgb, "galaxy_kungfu")
        if loc is None:
            return score, None
        tpl = self.templates["galaxy_kungfu"]
        return score, (loc[0] + tpl.shape[1] // 2, loc[1] + tpl.shape[0] // 2)

    def galaxy_index(self, rgb: np.ndarray) -> tuple[int | None, float | None]:
        """读星系底部唯一绿色指示点，换算0..17号世界。"""
        roi = rgb[980:1035, 450:1500].astype(np.int16)
        r, g, b = roi[..., 0], roi[..., 1], roi[..., 2]
        mask = ((g > 120) & ((g - r) > 35) & ((g - b) > 20)).astype(np.uint8)
        n, labels, stats, cents = cv2.connectedComponentsWithStats(mask, 8)
        dots = []
        for i in range(1, n):
            x, y, w, h, area = [int(v) for v in stats[i]]
            cx = float(cents[i][0]) + 450.0
            if 14 <= w <= 32 and 14 <= h <= 32 and area >= 150:
                dots.append((area, cx))
        if len(dots) != 1:
            return None, None
        cx = dots[0][1]
        raw_idx = int(round((cx - GALAXY_DOT_X0) / GALAXY_DOT_STEP))
        expected_x = GALAXY_DOT_X0 + GALAXY_DOT_STEP * raw_idx
        if (0 <= raw_idx < GALAXY_WORLD_COUNT
                and abs(cx - expected_x) <= GALAXY_DOT_TOLERANCE):
            # 轮盘首尾相接但打开/滑动动画期间指示点会暂时偏到相邻位置；
            # 只接受落在18个标定位置附近的读数；动画经过的中间位置返回None。
            return raw_idx, cx
        return None, cx

    def galaxy_page_visible(self, rgb: np.ndarray) -> bool:
        """判断当前是否确实是星系页：底部18个指示点位置呈“17灰+1亮”。"""
        gray = self.gray(rgb)
        if gray.shape[0] <= GALAXY_DOT_Y or gray.shape[1] <= int(GALAXY_DOT_X0 + GALAXY_DOT_STEP * 17) + 1:
            return False
        values = []
        for i in range(GALAXY_WORLD_COUNT):
            x = int(round(GALAXY_DOT_X0 + GALAXY_DOT_STEP * i))
            values.append(int(gray[GALAXY_DOT_Y, x]))
        dim = sum(35 <= value <= 75 for value in values)
        bright = sum(value >= 80 for value in values)
        return dim >= 15 and bright >= 1 and dim + bright >= 17

    def galaxy_locked(self, rgb: np.ndarray) -> bool:
        """当前居中的世界是否带锁（仅导航到目标世界后调用）。"""
        x0, y0, x1, y1 = GALAXY_LOCK_ROI
        if rgb.shape[0] < y1 or rgb.shape[1] < x1:
            return False
        sub = rgb[y0:y1, x0:x1].astype(np.int16)
        r, g, b = sub[..., 0], sub[..., 1], sub[..., 2]
        lavender = ((r > 90) & (g > 90) & (b > 115)
                    & ((b - r) > 12) & (np.abs(r - g) < 25))
        return int(lavender.sum()) >= 800

    @staticmethod
    def _fraction(mask: np.ndarray, box: tuple[int, int, int, int]) -> float:
        x0, y0, x1, y1 = box
        reg = mask[y0:y1, x0:x1]
        return float(reg.mean()) if reg.size else 0.0

    def is_purple_button(self, rgb: np.ndarray, box: tuple[int, int, int, int], min_fraction=0.25) -> bool:
        x0, y0, x1, y1 = box
        a = rgb[y0:y1, x0:x1].astype(np.int16)
        r, g, b = a[..., 0], a[..., 1], a[..., 2]
        purple = (b > 130) & ((b - g) > 45) & ((r - g) > 15) & (r > 80)
        return (float(purple.mean()) if purple.size else 0.0) >= min_fraction

    def has_continue_prompt(self, rgb):
        # “通关条件”奶油面板 + 正中紫色【继续】同时存在才算；只按紫色会把滚动中的选卡图标误认成继续。
        if not self.is_purple_button(rgb, (865, 700, 1045, 780), 0.25):
            return False
        reg = rgb[300:650, 600:1320].astype(np.int16)
        cream = ((reg[..., 0] > 190) & (reg[..., 1] > 180) & (reg[..., 2] > 100)
                 & ((reg[..., 0] - reg[..., 2]) > 15))
        return float(cream.mean()) >= 0.78

    def has_chooser(self, rgb):
        # 卡槽未满时右下开始按钮变暗，紫色判据会失效；顶部“选择你的植物”始终不变。
        return self.match(rgb, "chooser_title")[0] >= 0.90 or self.is_purple_button(rgb, (1565, 955, 1900, 1050), 0.24)

    def has_start_wave_button(self, rgb):
        """准备阶段的右上紫色【开始战斗】还在，说明点击尚未被游戏接受/尚未进入战斗。"""
        return self.is_purple_button(rgb, (1520, 110, 1810, 210), 0.25)

    def has_pause_menu(self, rgb):
        return self.is_purple_button(rgb, (1190, 938, 1470, 1020), 0.25)

    def has_exit_confirm(self, rgb):
        return self.is_purple_button(rgb, (1050, 695, 1290, 805), 0.25)

    def has_level_panel(self, rgb):
        a = rgb.astype(np.int16)
        r, g, b = a[..., 0], a[..., 1], a[..., 2]
        green = (g > 130) & ((g - r) > 38) & ((g - b) > 35)
        return self._fraction(green, (790, 785, 1130, 885)) >= 0.18

    def is_ready_banner(self, rgb, threshold=0.95):
        score, _ = self.match(rgb, "ready_banner")
        return score >= threshold, score

    def deck_scores(self, rgb):
        """只在左侧第1/2/3槽内匹配无阶数/无阳光数字的卡面，避免跨账号误报。

        模板只保留植物脸部/主体图案，不含右侧的阶数徽章和阳光费用；
        因此卡牌等级、阳光数、选中后的费用覆盖不会改变识别结果。
        模板比槽位小，在当前槽矩形内取最高匹配分；不会搜索到其他槽位。
        """
        out = {}
        for key, name in (
            ("original_sunflower", "deck_slot1_original_sunflower"),
            ("imitater_sunflower", "deck_slot2_imitater_sunflower"),
            ("white_radish", "deck_slot3_white_radish"),
        ):
            x0, y0, x1, y1 = DECK_BOXES[key]
            roi = rgb[y0:y1, x0:x1]
            tpl = self.templates[name]
            if roi.shape[0] < tpl.shape[0] or roi.shape[1] < tpl.shape[1]:
                out[key] = -1.0
            else:
                gray_roi = np.ascontiguousarray(self.gray(roi))
                res = cv2.matchTemplate(gray_roi, tpl, cv2.TM_CCOEFF_NORMED)
                out[key] = float(res.max())
        return out

    def find_seed_card(self, rgb: np.ndarray, key: str):
        """在滚动网格中定位目标卡面，返回(分数, 脸中心, 左上角包围框)。

        选卡模板同样裁掉了右侧阶数盾牌和阳光费用，只匹配植物本体图案；
        返回框是“脸框”而不是完整卡牌外框，用来点击脸部中心及判断是否完整可见。
        """
        tpl = self.seed_templates[key]
        x0, y0, x1, y1 = (200, 570, 1130, 950)
        roi = np.ascontiguousarray(rgb[y0:y1, x0:x1, :3])
        res = cv2.matchTemplate(roi, tpl, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(res)
        left, top = int(loc[0] + x0), int(loc[1] + y0)
        h, w = tpl.shape[:2]
        return float(mx), (left + w // 2, top + h // 2), {"left": left, "top": top, "width": w, "height": h}

    def read_seed_cost(self, rgb: np.ndarray, box: dict) -> int | None:
        """读取选卡网格里原始向日葵右下角的阳光费用数字；不依赖本机固定65。"""
        left, top, width, height = (int(box[k]) for k in ("left", "top", "width", "height"))
        x0, y0 = left + width - 6, top + height - 24
        x1, y1 = min(rgb.shape[1], left + 138), min(rgb.shape[0], top + height + 28)
        if x1 <= x0 or y1 <= y0:
            return None
        reading = self._recognize_roi(rgb, (x0, y0, x1, y1), 205)
        if reading.present and reading.value is not None and 1 <= reading.value <= 999:
            return int(reading.value)
        return None

    def read_deck_sunflower_cost(self, rgb: np.ndarray) -> int | None:
        """从左侧第1槽已选原始向日葵的右下角读费用，供人工选卡/续跑使用。"""
        reading = self._recognize_roi(rgb, (112, 180, 184, 226), 205)
        if reading.present and reading.value is not None and 1 <= reading.value <= 999:
            return int(reading.value)
        return None

    def deck_filled_count(self, rgb: np.ndarray) -> int:
        """左侧8槽占用数：亮度有变化且内部有足够密度的真实卡面边缘。

        旧版只看灰度标准差≥50。2026-12-17实机清空后所有槽为空，但第4个透明
        空槽透出的背景花纹std=53.24，被误计为还残留1张，导致100轮无法开始。
        空槽是平滑明暗/背景轮廓，真实卡牌有密集插画边缘：
          空槽(本次) std53.24，Sobel幅值>80的占比0.088；最花的空槽占比0.281。
          低对比真实卡牌std36.25仍可达0.453；已知真实卡牌最低边缘占比0.308。
        因此用std>=30且高梯度占比>=0.295联合判定，既排除背景透色，也不漏暗色卡。
        """
        gray = self.gray(rgb)
        count = 0
        for i in range(8):
            y0 = 123 + i * 112
            roi = gray[y0:y0 + 94, 25:170]
            if not roi.size or float(roi.std()) < 30.0:
                continue
            gx = cv2.Sobel(roi, cv2.CV_32F, 1, 0, ksize=3)
            gy = cv2.Sobel(roi, cv2.CV_32F, 0, 1, ksize=3)
            edge_fraction = float(np.mean(np.sqrt(gx * gx + gy * gy) > 80.0))
            if edge_fraction >= 0.295:
                count += 1
        return count

    def _recognize_roi(self, rgb: np.ndarray, roi, threshold=205):
        x0, y0, x1, y1 = roi
        sub = rgb[y0:y1, x0:x1].astype(np.int16)
        r, g, b = sub[..., 0], sub[..., 1], sub[..., 2]
        mask = ((r > threshold) & (g > threshold) & (b > threshold - 10)).astype(np.uint8)
        n, lab, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
        comps = []
        for i in range(1, n):
            x, y, w, h, area = [int(v) for v in stats[i]]
            if h >= 24 and 5 <= w <= 32 and area >= 80:
                comps.append((x, y, w, h, area))
        comps.sort(key=lambda c: c[0])
        if not comps:
            return CounterReading(False, None, "", "")
        chars = []
        packed = []
        for x, y, w, h, area in comps:
            glyph = (mask[y:y + h, x:x + w] * 255).astype(np.uint8)
            norm = cv2.resize(glyph, (28, 36), interpolation=cv2.INTER_AREA) > 127
            packed.append(np.packbits(norm).tobytes())
            best_ch, best_score = "?", 0.0
            for ch, tpl in self.digits.items():
                inter = np.logical_and(norm, tpl).sum()
                union = np.logical_or(norm, tpl).sum()
                score = float(inter) / float(union)
                if score > best_score:
                    best_ch, best_score = ch, score
            chars.append(best_ch if best_score >= 0.58 else "?")
        fp = hashlib.sha1(b"|".join(packed)).hexdigest()[:12]
        raw = "".join(chars)
        value = int(raw) if raw.isdigit() else None
        if len(raw) >= 5:
            # 千分位逗号仅用于显示；未知数字用 ? 保留，绝不猜金额。
            text = f"{int(raw) if raw.isdigit() else raw:,}" if raw.isdigit() else raw
        else:
            text = raw
        return CounterReading(True, value, text, fp)

    def read_counter(self, rgb: np.ndarray) -> CounterReading:
        return self._recognize_roi(rgb, COUNTER_ROI, 205)

    def read_map_balance(self, rgb: np.ndarray) -> CounterReading:
        return self._recognize_roi(rgb, MAP_BALANCE_ROI, 215)

    def read_sun(self, rgb: np.ndarray) -> CounterReading:
        """准备阶段左上角阳光余额；每确认种下一株灰色复制体会准确减少65。"""
        return self._recognize_roi(rgb, SUN_ROI, 215)

    def imitater_selected(self, rgb: np.ndarray, threshold: float = -8.0) -> tuple[bool, float]:
        """看第二卡槽是否处于可落点状态：选中后卡面由冷蓝灰变为暖黄绿，R-B明显升高。"""
        roi = rgb[IMITATER_CARD_ROI[1]:IMITATER_CARD_ROI[3], IMITATER_CARD_ROI[0]:IMITATER_CARD_ROI[2]].astype(np.int16)
        score = float((roi[..., 0] - roi[..., 2]).mean())
        return score > threshold, score

    def plant_occupancy(self, rgb: np.ndarray, cells=None, threshold: int = 1600) -> dict:
        """种植刚完成时独立看整地：逐格高饱和橙黄花瓣面积，防止只信输入计数。

        只用于准备阶段（背景稳定、向日葵明亮）。进入战斗后的金光/爆炸会改变颜色，
        不能拿该指标评价收益。
        """
        hsv = cv2.cvtColor(np.ascontiguousarray(rgb[..., :3]), cv2.COLOR_RGB2HSV)
        counts = []
        for x, y in (cells or PLANT_CELLS):
            roi = hsv[y - 85:y + 85, x - 85:x + 85]
            mask = ((roi[..., 0] >= 8) & (roi[..., 0] <= 24)
                    & (roi[..., 1] >= 185) & (roi[..., 2] >= 170))
            counts.append(int(mask.sum()))
        return {"occupied": [i for i, n in enumerate(counts) if n >= threshold],
                "occupied_count": sum(n >= threshold for n in counts), "pixel_counts": counts}
