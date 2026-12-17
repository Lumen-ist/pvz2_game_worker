"""为「金币余额/右下角收集读数」生成轻量数字模板（无第三方 OCR 依赖）。

从本次真实截图里取白色数字连通域，人工标注已知金额：
  右下角收集读数：302,118
  地图顶部金币：297,618 / 302,118
  战斗顶部阳光：2500 (用来补数字 5)
旧参考图顶部金币：266,588
模板统一拉伸为 28×36 的 0/1 掩码；运行时按连通域逐字匹配。
初始样本曾缺4；由首次自动重选卡组后真实读数324,118补上了数字4。
若以后遇到尚未采集的字形，仍只做指纹稳定性比较，不猜金额。
"""

from __future__ import annotations

import os
import sys

import cv2
import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "assets", "coinfarm", "digits")
TW, TH = 28, 36

SAMPLES = [
    ("refs/coinfarm/p2_sweep_2.png", (1550, 995, 1720, 1045), "302118"),
    ("refs/coinfarm/00_start.png", (1600, 20, 1760, 70), "297618"),
    ("refs/coinfarm/p2_back_map_confirmed.png", (1600, 20, 1760, 70), "302118"),
    ("refs/r7_final.png", (1600, 20, 1770, 70), "266588"),
    ("refs/coinfarm/20_setup_ready.png", (60, 20, 200, 70), "2500"),
    ("refs/coinfarm/78_ocr_324118.png", (1550, 995, 1720, 1045), "324118"),
]


def glyphs(rgb, roi):
    x0, y0, x1, y1 = roi
    sub = rgb[y0:y1, x0:x1].astype(np.int16)
    r, g, b = sub[..., 0], sub[..., 1], sub[..., 2]
    mask = ((r > 205) & (g > 205) & (b > 195)).astype(np.uint8)
    n, lab, stats, cents = cv2.connectedComponentsWithStats(mask, 8)
    comps = []
    for i in range(1, n):
        x, y, w, h, area = [int(v) for v in stats[i]]
        if h >= 24 and 6 <= w <= 30 and area >= 90:
            comps.append((x, y, w, h, area))
    comps.sort(key=lambda c: c[0])
    return mask, comps


def main():
    os.makedirs(OUT, exist_ok=True)
    samples = {str(d): [] for d in range(10)}
    for rel, roi, label in SAMPLES:
        rgb = np.asarray(Image.open(os.path.join(ROOT, rel)).convert("RGB"))
        mask, comps = glyphs(rgb, roi)
        print(rel, len(comps), label)
        if len(comps) != len(label):
            raise SystemExit(f"数字切分数量不符 {rel}: {comps}")
        for ch, (x, y, w, h, area) in zip(label, comps):
            glyph = (mask[y:y + h, x:x + w] * 255).astype(np.uint8)
            norm = cv2.resize(glyph, (TW, TH), interpolation=cv2.INTER_AREA) > 127
            samples[ch].append(norm)
    for ch, arr in samples.items():
        if not arr:
            continue
        # 多样本按投票平均，保留抗锯齿边缘差异。
        avg = np.mean(np.stack(arr).astype(np.float32), axis=0) >= 0.5
        img = Image.fromarray((avg * 255).astype(np.uint8), "L")
        img.save(os.path.join(OUT, f"{ch}.png"))
        print("digit", ch, "from", len(arr), "samples")


if __name__ == "__main__":
    main()
