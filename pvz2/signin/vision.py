"""签到界面识别：位置无关的高亮框/绿勾、季节主题红点辅助证据。

没有用固定格子坐标，也不依赖奖励图内容：每天奖励、数量、排列都可能改变；
只识别“今日高亮框”与其内是否出现绿色完成勾。旧版真实截图验证：
高亮框约291x248、纯绿填充率0.19；绿勾约85x61、填充率0.32。
用比例/包含关系而不是绝对坐标，可适配不同天数、滚动位置与分辨率缩放后的同一界面家族。
"""
from __future__ import annotations

import cv2
import numpy as np

SIGNIN_ENTRY_ROI = (230, 60, 420, 235)


def _bright_green(rgb: np.ndarray) -> np.ndarray:
    r = rgb[..., 0].astype(np.int16)
    g = rgb[..., 1].astype(np.int16)
    b = rgb[..., 2].astype(np.int16)
    return ((g > 200) & (r < 80) & (b < 80)).astype(np.uint8)


def analyze_calendar(rgb: np.ndarray) -> dict:
    """返回签到月历高亮框、框内绿勾；不猜任何按钮文案。"""
    n, labels, stats, _ = cv2.connectedComponentsWithStats(_bright_green(rgb), 8)
    green = []
    for i in range(1, n):
        x, y, w, h, area = [int(v) for v in stats[i]]
        if area >= 80:
            green.append({"x0": x, "y0": y, "x1": x + w - 1, "y1": y + h - 1,
                          "width": w, "height": h, "area": area, "fill": round(area / float(w * h), 3)})
    frames = [c for c in green if 180 <= c["width"] <= 500 and 150 <= c["height"] <= 400
              and 0.55 <= c["width"] / c["height"] <= 1.6 and 0.04 <= c["fill"] <= 0.6]
    if not frames:
        return {"calendar": False, "today_checked": False, "frame": None, "mark": None,
                "green_components": green}
    frame = max(frames, key=lambda c: c["area"])
    marks = []
    for c in green:
        if not 300 <= c["area"] <= 5000 or c is frame:
            continue
        if not 35 <= c["width"] <= 150 or not 25 <= c["height"] <= 120:
            continue
        cx, cy = (c["x0"] + c["x1"]) / 2, (c["y0"] + c["y1"]) / 2
        if frame["x0"] + 8 < cx < frame["x1"] - 8 and frame["y0"] + 8 < cy < frame["y1"] - 8:
            marks.append(c)
    mark = max(marks, key=lambda c: c["area"]) if marks else None
    frame = dict(frame, cx=round((frame["x0"] + frame["x1"]) / 2, 1),
                 cy=round((frame["y0"] + frame["y1"]) / 2, 1))
    return {"calendar": True, "today_checked": mark is not None, "frame": frame, "mark": mark,
            "mark_count": len(marks), "green_components": green}


def red_badge(rgb: np.ndarray, roi=SIGNIN_ENTRY_ROI) -> dict:
    """只作辅助：季节换肤下签到按钮右上红感叹号，不是“已签”的唯一判据。"""
    x0, y0, x1, y1 = roi
    reg = rgb[y0:y1, x0:x1].astype(np.int16)
    r, g, b = reg[..., 0], reg[..., 1], reg[..., 2]
    mask = (r > 185) & (g < 100) & (b < 110) & ((r - g) > 110)
    ys, xs = np.nonzero(mask)
    count = int(len(xs))
    return {"present": count >= 200, "red_pixels": count,
            "center": [round(float(xs.mean() + x0), 1), round(float(ys.mean() + y0), 1)] if count else None}


def frame_delta(a: np.ndarray | None, b: np.ndarray | None) -> float:
    if a is None or b is None or a.shape != b.shape:
        return 999.0
    return float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean())
