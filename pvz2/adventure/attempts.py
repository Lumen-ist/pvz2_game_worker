"""从植物探险列表行读取真实剩余次数（轻量本地视觉，不依赖外部OCR）。

2026-12-18实机：领取后本地按旧值-1得到0，但游戏里完整显示了“剩余次数：1”；
因为跨日恢复次数后本地并不知道。扫描/领奖必须以这行实际数字为权威。

每行在固定1920×1080卡位，数字“剩余次数：N”的N在该行卡位中心上方约104px、
x≈822..850。用亮黄色填充的连通域分离单字；1–5五个原型的二值形状经32×40
归一化后，允许±2px平移取最大IoU，避免抗锯齿/背景造成的一像素错位误判。
当前游戏剩余次数范围实测最大5；未收录/低置信数字返回None，绝不猜。
"""
from __future__ import annotations

from functools import lru_cache
import os

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DIGIT_DIR = os.path.join(ROOT, "assets", "adventure", "digits")
SLOT_CENTERS_Y = (442, 682, 920)
ROI_X0, ROI_X1 = 816, 856
NORM_W, NORM_H = 32, 40
MIN_CONFIDENCE = 0.70
MIN_MARGIN = 0.08


@lru_cache(maxsize=1)
def _templates():
    out = {digit: [] for digit in range(1, 6)}
    for fn in sorted(os.listdir(DIGIT_DIR)):
        if not fn.endswith(".png") or not fn[0].isdigit():
            continue
        im = cv2.imdecode(np.fromfile(os.path.join(DIGIT_DIR, fn), dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
        if im is None or im.shape != (NORM_H, NORM_W):
            raise RuntimeError(f"探险次数数字模板缺失或尺寸错误：{fn}")
        out[int(fn[0])].append(im > 127)
    if any(not variants for variants in out.values()):
        raise RuntimeError("探险次数数字模板不完整：1–5每类至少一个原型")
    return out


def _extract_digit(rgb, slot):
    if slot not in (0, 1, 2):
        return None, {"value": None, "reason": "bad_slot"}
    rgb = np.asarray(rgb)
    if rgb.ndim != 3 or rgb.shape[0] < 1080 or rgb.shape[1] < 1920:
        return None, {"value": None, "reason": "bad_frame"}
    cy = SLOT_CENTERS_Y[slot]
    reg = rgb[cy - 112:cy - 64, ROI_X0:ROI_X1, :3].astype(np.int16)
    r, g, b = reg[..., 0], reg[..., 1], reg[..., 2]
    # 与背景独立：数字是明亮的暖黄色描边字，不是纯白，也有别于绿色加号。
    mask = ((r > 170) & (g > 130) & (b < 150) & ((r - b) > 55) & ((g - b) > 25)).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    candidates = []
    for i in range(1, n):
        x, y, w, h, area = [int(v) for v in stats[i]]
        # 实测1宽约11px、2–5宽约20–23px、高约30px、面积约200–360px。
        # 同ROI里的绿色加号反光/底部金色分隔线宽高和面积均不在此范围。
        if 180 <= area <= 450 and 10 <= w <= 27 and 28 <= h <= 33 and x <= 10:
            candidates.append((x, y, w, h, i))
    if len(candidates) != 1:
        return None, {"value": None, "reason": "no_single_digit", "candidates": len(candidates)}
    x, y, w, h, index = candidates[0]
    glyph = (labels == index).astype(np.uint8)
    norm = cv2.resize(glyph, (NORM_W, NORM_H), interpolation=cv2.INTER_AREA) > 0
    return norm, {"box": [int(ROI_X0 + x), int(cy - 112 + y), int(w), int(h)]}


def _tolerant_iou(a: np.ndarray, b: np.ndarray, max_shift: int = 2) -> float:
    """允许小范围平移的IoU；紧框缩放到同尺寸时不同背景可能使边缘相差1px。"""
    best = 0.0
    h, w = a.shape
    for dy in range(-max_shift, max_shift + 1):
        for dx in range(-max_shift, max_shift + 1):
            shifted = np.zeros_like(a)
            y0, y1 = max(0, dy), min(h, h + dy)
            x0, x1 = max(0, dx), min(w, w + dx)
            shifted[y0:y1, x0:x1] = a[y0 - dy:y1 - dy, x0 - dx:x1 - dx]
            union = int((shifted | b).sum())
            score = float((shifted & b).sum()) / float(union) if union else 0.0
            if score > best:
                best = score
    return best


def analyze_remaining_attempts(rgb, slot: int) -> dict:
    norm, info = _extract_digit(rgb, slot)
    if norm is None:
        return info
    # 同数字允许有多个跨主题光照原型（如2b/3b）；分类取该数字各自最高分。
    scores = {digit: max(_tolerant_iou(norm, tmpl) for tmpl in variants)
              for digit, variants in _templates().items()}
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    digit, best = ranked[0]
    second = ranked[1][1] if len(ranked) > 1 else 0.0
    info.update(confidence=round(best, 3), runner_up=round(second, 3), margin=round(best - second, 3))
    if best < MIN_CONFIDENCE or best - second < MIN_MARGIN:
        info.update(value=None, reason="low_confidence")
        return info
    info["value"] = int(digit)
    return info


def read_remaining_attempts(rgb, slot: int) -> int | None:
    return analyze_remaining_attempts(rgb, slot).get("value")
