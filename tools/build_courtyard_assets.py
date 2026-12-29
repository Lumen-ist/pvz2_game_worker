"""Build the local 创意庭院 assets from real screenshots.

Outputs:
  assets/courtyard/coin_play.png    金色【游玩币】图标（透明底裁切）
  assets/courtyard/coin_create.png  紫色【创作币】图标（透明底裁切）
  assets/courtyard/digits/0..9.png  创作关卡底部货币数字的本地字形原型

数字原型来自已入库的真实游戏截图右上角余额（与货币栏同一套字体），缩到货币栏
实测的 23px 字高后归一到 28×36；这样不依赖系统字体或外部 OCR 服务。
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "courtyard"
DIGITS = OUT / "digits"

# 文件名 -> 该截图右上角余额（实测 OCR 与画面读数一致）。
BALANCE_SOURCES = [
    ("refs/friend_like/20261217_daily_open.png", "1679958"),
    ("refs/coinfarm/p2_back_map_confirmed.png", "302118"),
    ("refs/coinfarm/80_map_324118.png", "324118"),
    ("refs/coinfarm/00_start.png", "297618"),
    ("refs/signin/home_20261217_unsigned_reference.png", "485678"),
]

# 2026-12-28 用户提供的【创作关卡】截图（1909×1059）中两个货币图标的位置。
COINS = {
    "coin_play.png": ("tests/fixtures/courtyard_1909.png", (596, 968), 40),
    "coin_create.png": ("tests/fixtures/courtyard_1909.png", (880, 971), 40),
}

# 创作关卡右上角橙色关闭 X（来自 1920×1080 实机截图）。
CY_CLOSE_BOX = (1590, 84, 1652, 156)


def _rgb(path: Path) -> np.ndarray:
    with Image.open(path) as im:
        return np.asarray(im.convert("RGB"))


def _digit_components(rgb: np.ndarray) -> list[np.ndarray]:
    """从右上角余额里分离亮白数字；逗号高度不够，会被自然过滤。"""
    sub = np.asarray(rgb, dtype=np.int16)[20:75, 1500:1810]
    r, g, b = sub[..., 0], sub[..., 1], sub[..., 2]
    mask = ((r > 215) & (g > 215) & (b > 205)).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    comps = []
    for i in range(1, n):
        x, y, w, h, area = (int(v) for v in stats[i])
        if h >= 24 and 5 <= w <= 26 and area >= 70:
            comps.append((x, (labels[y:y + h, x:x + w] == i)))
    comps.sort(key=lambda it: it[0])
    return [glyph for _, glyph in comps]


def build_digits():
    DIGITS.mkdir(parents=True, exist_ok=True)
    made: dict[str, tuple[str, tuple[int, int]]] = {}
    for rel, value in BALANCE_SOURCES:
        rgb = _rgb(ROOT / rel)
        glyphs = _digit_components(rgb)
        if len(glyphs) != len(value):
            raise RuntimeError(f"{rel}: 期望 {len(value)} 位 {value}，实际分离到 {len(glyphs)} 个数字")
        for ch, glyph in zip(value, glyphs):
            if ch in made:
                continue
            h, w = glyph.shape
            # 顶部余额约 31–32px 高，货币栏实测 23px 高；先缩到真实高度，再归一化。
            small = cv2.resize(
                (glyph * 255).astype(np.uint8),
                (max(1, round(w * 23 / h)), 23),
                interpolation=cv2.INTER_AREA,
            ) > 127
            norm = cv2.resize(
                (small * 255).astype(np.uint8), (28, 36), interpolation=cv2.INTER_AREA
            ) > 127
            Image.fromarray((norm * 255).astype(np.uint8), "L").save(DIGITS / f"{ch}.png")
            made[ch] = (rel, (w, h))
    missing = [str(d) for d in range(10) if str(d) not in made]
    if missing:
        raise RuntimeError(f"数字原型缺失：{', '.join(missing)}")
    print("digits:", " ".join(sorted(made)))


def build_coins():
    OUT.mkdir(parents=True, exist_ok=True)
    for name, (rel, (cx, cy), radius) in COINS.items():
        with Image.open(ROOT / rel) as source:
            rgba = np.asarray(source.convert("RGBA")).copy()
        half = radius + 2
        crop = rgba[cy - half:cy + half, cx - half:cx + half].copy()
        h, w = crop.shape[:2]
        yy, xx = np.mgrid[0:h, 0:w]
        dist = np.sqrt((xx - (w - 1) / 2) ** 2 + (yy - (h - 1) / 2) ** 2)
        # 边缘做 1.2px 羽化，去掉矩形游戏底色；保留金币自身的深色描边。
        alpha = np.clip((radius + 0.6 - dist) / 1.2, 0.0, 1.0)
        crop[..., 3] = (alpha * 255).astype(np.uint8)
        Image.fromarray(crop, "RGBA").save(OUT / name)
        print(name, crop.shape[1], "x", crop.shape[0])


def build_cy_close():
    x0, y0, x1, y1 = CY_CLOSE_BOX
    with Image.open(ROOT / "refs" / "cy_panel.png") as source:
        crop = source.convert("RGB").crop(CY_CLOSE_BOX)
    crop.save(ROOT / "assets" / "templates" / "cy_close_x.png")
    print("cy_close_x.png", crop.width, "x", crop.height)


if __name__ == "__main__":
    build_digits()
    build_coins()
    build_cy_close()
