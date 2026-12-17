"""颜色算子：用于"找高亮框 / 找勾"这类不适合模板匹配的场景。

签到格子的问题是：绿框包住的**内容每格都不一样**（金币、钻石、植物碎片……），
模板匹配会失效。但绿框本身的颜色是恒定的，所以改用颜色连通域来找。

实测（2026-11 签到面板）：
    绿框  291x248  空心  填充率 0.19
    绿勾   85x61   实心  填充率 0.32
两者的"纯绿色"像素都满足 G>200, R<80, B<80，而植物图标不满足，所以零误报。
"""

from __future__ import annotations

import numpy as np


def bright_green_mask(rgb: np.ndarray) -> np.ndarray:
    """纯绿色像素（绿勾 / 高亮框），排除植物插画的浅绿。"""
    r = rgb[..., 0].astype(np.int16)
    g = rgb[..., 1].astype(np.int16)
    b = rgb[..., 2].astype(np.int16)
    return (g > 200) & (r < 80) & (b < 80)


def golden_pixels(rgb: np.ndarray, box: dict) -> int:
    """统计区域内"金色"像素数。

    用于区分按钮的"可用/已用"两态——这类差异**只变颜色不变形状**，
    灰度模板匹配（NCC）区分不了（它对亮度不敏感，两态都能匹配到 1.00），
    必须改看颜色。实测好友【一键点赞】：可点 8356，已点 0。
    """
    r = rgb[..., 0].astype(np.int16)
    g = rgb[..., 1].astype(np.int16)
    b = rgb[..., 2].astype(np.int16)
    mask = (r > 150) & (g > 100) & (g < 200) & (b < 120)
    region = mask[box["y0"]:box["y1"], box["x0"]:box["x1"]]
    return int(region.sum())


def components(mask: np.ndarray, min_area: int = 300) -> list[dict]:
    """8 邻域连通域，返回面积与包围盒。只处理真彩像素，够快。"""
    pts = np.argwhere(mask)
    if len(pts) == 0:
        return []

    alive = {tuple(int(v) for v in p) for p in pts}
    out: list[dict] = []

    while alive:
        seed = alive.pop()
        stack = [seed]
        ys, xs = [seed[0]], [seed[1]]
        while stack:
            cy, cx = stack.pop()
            for ny, nx in (
                (cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1),
                (cy + 1, cx + 1), (cy - 1, cx - 1), (cy + 1, cx - 1), (cy - 1, cx + 1),
            ):
                if (ny, nx) in alive:
                    alive.remove((ny, nx))
                    stack.append((ny, nx))
                    ys.append(ny)
                    xs.append(nx)
        if len(ys) >= min_area:
            out.append(
                {
                    "area": len(ys),
                    "x0": min(xs), "y0": min(ys),
                    "x1": max(xs), "y1": max(ys),
                }
            )
    return out


def center(box: dict) -> tuple[int, int]:
    return (box["x0"] + box["x1"]) // 2, (box["y0"] + box["y1"]) // 2


def find_frame(mask: np.ndarray, min_w: int = 180, min_h: int = 150) -> dict | None:
    """找"高亮描边框"：足够大且空心。"""
    for comp in components(mask):
        w = comp["x1"] - comp["x0"]
        h = comp["y1"] - comp["y0"]
        if w >= min_w and h >= min_h:
            return comp
    return None


def find_mark_inside(mask: np.ndarray, frame: dict) -> dict | None:
    """找框内的绿勾（实心小块）。"""
    for comp in components(mask):
        if not (300 <= comp["area"] <= 5000):
            continue
        cx, cy = center(comp)
        if frame["x0"] < cx < frame["x1"] and frame["y0"] < cy < frame["y1"]:
            return comp
    return None
