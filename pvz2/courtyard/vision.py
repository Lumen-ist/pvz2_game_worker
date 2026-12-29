"""创意庭院本地视觉：动态定位创意庭院入口、读取两种货币、识别关闭 X。

竞技面板里的「创意庭院」位置会随版本/活动变化，因此这里不写死该入口坐标：
  1. 用竞技弹窗大块紫色底估出矩形范围（模板 arena_anchor 仅作兜底确认）；
  2. 只在该矩形内搜索「创意庭院」字样模板；
  3. 进入【创作关卡】后，在底部两条固定货币栏里读取白色数字。

货币数字用本仓库 assets/courtyard/digits 的 0–9 字形原型做小范围平移容错 IoU，
不调用系统字体或外部 OCR。
"""

from __future__ import annotations

import os
from functools import lru_cache

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TEMPLATE_DIR = os.path.join(ROOT, "assets", "templates")
DIGIT_DIR = os.path.join(ROOT, "assets", "courtyard", "digits")

CURRENCY_ROIS = {
    "play": (632, 890, 812, 1000),      # 金色游玩币数字（不含左侧金币图标/上方卡片文字）
    "create": (925, 890, 1100, 1000),   # 紫色创作币数字（不含左侧金币图标/上方卡片文字）
}
ARENA_FALLBACK_BOX = (790, 520, 1720, 950)
NORM_W, NORM_H = 28, 36
MIN_DIGIT_HEIGHT = 18
MAX_DIGIT_HEIGHT = 34
MIN_DIGIT_WIDTH = 5
MIN_DIGIT_AREA = 45
MIN_DIGIT_CONFIDENCE = 0.60
MIN_DIGIT_MARGIN = 0.05
ENTRY_MIN_SCORE = 0.75
CY_ANCHOR_MIN_SCORE = 0.75
CY_CLOSE_MIN_SCORE = 0.75


def _read_gray(path: str) -> np.ndarray:
    data = np.fromfile(path, dtype=np.uint8)
    image = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)
    if image is None:
        raise FileNotFoundError(f"创意庭院模板缺失或无法读取：{path}")
    return image


def _gray(rgb: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(np.ascontiguousarray(rgb[..., :3]), cv2.COLOR_RGB2GRAY)


@lru_cache(maxsize=1)
def _digit_templates() -> dict[str, list[np.ndarray]]:
    if not os.path.isdir(DIGIT_DIR):
        raise FileNotFoundError(f"创意庭院数字模板目录缺失：{DIGIT_DIR}（先运行 tools/build_courtyard_assets.py）")
    out: dict[str, list[np.ndarray]] = {}
    for fn in sorted(os.listdir(DIGIT_DIR)):
        if not fn.endswith(".png") or not fn[0].isdigit():
            continue
        glyph = _read_gray(os.path.join(DIGIT_DIR, fn))
        if glyph.shape != (NORM_H, NORM_W):
            raise RuntimeError(f"创意庭院数字模板 {fn} 尺寸应为 {NORM_W}x{NORM_H}")
        out.setdefault(fn[0], []).append(glyph > 127)
    missing = [str(d) for d in range(10) if str(d) not in out]
    if missing:
        raise RuntimeError(f"创意庭院数字模板不完整，缺少 {', '.join(missing)}")
    return out


@lru_cache(maxsize=4)
def _template(name: str) -> np.ndarray:
    return _read_gray(os.path.join(TEMPLATE_DIR, name))


def _scaled_box(box, width: int, height: int, pad: int = 0):
    sx, sy = width / 1920.0, height / 1080.0
    x0, y0, x1, y1 = box
    return (
        max(0, int(np.floor(x0 * sx)) - pad),
        max(0, int(np.floor(y0 * sy)) - pad),
        min(width, int(np.ceil(x1 * sx)) + pad),
        min(height, int(np.ceil(y1 * sy)) + pad),
    )


def _match_in_box(rgb: np.ndarray, name: str, box, min_score: float):
    """在指定矩形内匹配模板，返回分、中心、命中左上角与模板尺寸。"""
    arr = np.asarray(rgb)
    gray = _gray(arr)
    h, w = gray.shape
    x0, y0, x1, y1 = _scaled_box(box, w, h)
    roi = gray[y0:y1, x0:x1]
    tpl = _template(name)
    th, tw = tpl.shape
    if roi.shape[0] < th or roi.shape[1] < tw:
        return {"score": -1.0, "center": None, "bbox": None, "threshold": min_score}
    result = cv2.matchTemplate(roi, tpl, cv2.TM_CCOEFF_NORMED)
    _, value, _, loc = cv2.minMaxLoc(result)
    score = float(value)
    left, top = x0 + int(loc[0]), y0 + int(loc[1])
    return {
        "score": round(score, 4),
        "center": [round(left + tw / 2.0, 1), round(top + th / 2.0, 1)],
        "bbox": [left, top, tw, th],
        "threshold": round(float(min_score), 3),
    }


def find_cy_anchor(rgb: np.ndarray) -> dict:
    """识别【创作关卡】绿色标题条。"""
    return _match_in_box(rgb, "cy_anchor.png", (740, 30, 1350, 245), CY_ANCHOR_MIN_SCORE)


def find_cy_close(rgb: np.ndarray) -> dict:
    """识别创作关卡右上角的橙色关闭 ×。"""
    return _match_in_box(rgb, "cy_close_x.png", (1490, 40, 1740, 225), CY_CLOSE_MIN_SCORE)


def _longest_span(flags: np.ndarray, max_gap: int = 16):
    """最长连续 True 段；允许中间少量边框/高光造成的断行。"""
    idx = np.flatnonzero(flags)
    if idx.size == 0:
        return None
    best = None
    start = prev = int(idx[0])
    for raw in idx[1:]:
        cur = int(raw)
        if cur - prev > max_gap + 1:
            if best is None or prev - start > best[1] - best[0]:
                best = (start, prev)
            start = cur
        prev = cur
    if best is None or prev - start > best[1] - best[0]:
        best = (start, prev)
    return best


def detect_arena_panel(rgb: np.ndarray) -> dict | None:
    """从竞技弹窗的紫色底估出矩形范围；不依赖某一行按钮。

    返回的坐标是 1920×1080 逻辑空间（若截图尺寸不同会换算回原图像素）。
    """
    arr = np.asarray(rgb)
    h, w = arr.shape[:2]
    if h < 500 or w < 1000:
        return None
    sx, sy = w / 1920.0, h / 1080.0
    x_lo, x_hi = int(760 * sx), int(1740 * sx)
    y_lo, y_hi = int(480 * sy), min(h, int(1000 * sy))
    roi = arr[y_lo:y_hi, x_lo:x_hi].astype(np.int16)
    r, g, b = roi[..., 0], roi[..., 1], roi[..., 2]
    # 实测弹窗底色约 (66,65,99)，其亮边/暗边及细小渐变都落在这个范围。
    mask = ((b - g > 10) & (b - r > 8) & (r > 35) & (r < 150)
            & (g > 30) & (g < 140) & (b > 55) & (b < 180))
    # 图标密集的几行紫色底会被遮住一部分，所以阈值放宽到 0.12；
    # 弹窗外的行实测最高约 0.09，仍能区分。
    rows = _longest_span(mask.mean(axis=1) > 0.12, max_gap=20)
    if rows is None:
        return None
    top, bottom = rows
    if bottom - top + 1 < 180:
        return None
    cols = _longest_span(mask[top:bottom + 1].mean(axis=0) > 0.10, max_gap=20)
    if cols is None:
        return None
    left, right = cols
    if right - left + 1 < 480:
        return None
    return {
        "x0": x_lo + left,
        "y0": y_lo + top,
        "x1": x_lo + right + 1,
        "y1": y_lo + bottom + 1,
        "width": right - left + 1,
        "height": bottom - top + 1,
    }


def find_creative_entry(rgb: np.ndarray, panel: dict | None = None) -> dict:
    """只在竞技矩形框内寻找「创意庭院」字样，返回其中心与命中分数。"""
    arr = np.asarray(rgb)
    panel = panel or detect_arena_panel(arr)
    if not panel:
        return {"score": -1.0, "center": None, "bbox": None, "panel": None, "threshold": ENTRY_MIN_SCORE}
    x0, y0, x1, y1 = (int(panel[k]) for k in ("x0", "y0", "x1", "y1"))
    gray = _gray(arr)
    roi = gray[y0:y1, x0:x1]
    tpl = _template("arena_courtyard.png")
    th, tw = tpl.shape
    if roi.shape[0] < th or roi.shape[1] < tw:
        return {"score": -1.0, "center": None, "bbox": None, "panel": panel, "threshold": ENTRY_MIN_SCORE}
    result = cv2.matchTemplate(roi, tpl, cv2.TM_CCOEFF_NORMED)
    _, value, _, loc = cv2.minMaxLoc(result)
    left, top = x0 + int(loc[0]), y0 + int(loc[1])
    return {
        "score": round(float(value), 4),
        "center": [round(left + tw / 2.0, 1), round(top + th / 2.0, 1)],
        "bbox": [left, top, tw, th],
        "panel": panel,
        "threshold": ENTRY_MIN_SCORE,
    }


def _tolerant_iou(a: np.ndarray, b: np.ndarray, max_shift: int = 2) -> float:
    best = 0.0
    h, w = a.shape
    for dy in range(-max_shift, max_shift + 1):
        for dx in range(-max_shift, max_shift + 1):
            shifted = np.zeros_like(a)
            y0, y1 = max(0, dy), min(h, h + dy)
            x0, x1 = max(0, dx), min(w, w + dx)
            shifted[y0:y1, x0:x1] = a[y0 - dy:y1 - dy, x0 - dx:x1 - dx]
            union = int((shifted | b).sum())
            if union:
                best = max(best, int((shifted & b).sum()) / float(union))
    return float(best)


def _read_numbers(rgb: np.ndarray, roi) -> dict:
    """读取指定货币栏 ROI 内的白色数字（纯数字，不含逗号）。"""
    arr = np.asarray(rgb)
    x0, y0, x1, y1 = (int(v) for v in roi)
    sub = arr[y0:y1, x0:x1].astype(np.int16)
    r, g, b = sub[..., 0], sub[..., 1], sub[..., 2]
    mask = ((r > 205) & (g > 205) & (b > 195)).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    comps = []
    for i in range(1, n):
        x, y, w, h, area = (int(v) for v in stats[i])
        if (MIN_DIGIT_HEIGHT <= h <= MAX_DIGIT_HEIGHT and MIN_DIGIT_WIDTH <= w <= 32
                and area >= MIN_DIGIT_AREA):
            comps.append((x, y, w, h, area, i))
    comps.sort(key=lambda c: c[0])
    result = {"value": None, "text": "", "digits": "", "confidence": None,
              "boxes": [], "roi": [x0, y0, x1, y1], "reason": ""}
    if not comps:
        result["reason"] = "no_digit"
        return result
    templates = _digit_templates()
    chars, confidences, boxes = [], [], []
    for x, y, w, h, _area, index in comps:
        glyph = (labels[y:y + h, x:x + w] == index).astype(np.uint8)
        norm = cv2.resize(glyph * 255, (NORM_W, NORM_H), interpolation=cv2.INTER_AREA) > 127
        scores = {ch: max(_tolerant_iou(norm, tpl) for tpl in variants)
                  for ch, variants in templates.items()}
        ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
        best_ch, best = ranked[0]
        runner_up = ranked[1][1] if len(ranked) > 1 else 0.0
        boxes.append([x0 + x, y0 + y, w, h])
        if best < MIN_DIGIT_CONFIDENCE or best - runner_up < MIN_DIGIT_MARGIN:
            chars.append("?")
            confidences.append(round(best, 3))
        else:
            chars.append(best_ch)
            confidences.append(round(best, 3))
    raw = "".join(chars)
    result.update(digits=raw, boxes=boxes, confidence=min(confidences) if confidences else None)
    if all(ch.isdigit() for ch in raw):
        value = int(raw)
        result.update(value=value, text=f"{value:,}")
    else:
        result.update(text=raw, reason="low_confidence")
    return result


def read_currencies(rgb: np.ndarray) -> dict:
    """读取创作关卡底部【游玩币】【创作币】数字。"""
    arr = np.asarray(rgb)
    if arr.ndim != 3 or arr.shape[2] < 3:
        raise ValueError("需要 RGB 截图")
    h, w = arr.shape[:2]
    if h < 900 or w < 1500:
        raise ValueError(f"截图尺寸过小：{w}x{h}")
    out = {}
    for key, base in CURRENCY_ROIS.items():
        # 同时兼容 1920×1080 设备截图与 1909×1059 的窗口截图：
        # 横向按图宽缩放；纵向不猜固定行号，直接沿两条深橄榄色货币栏的底色定位，
        # 这样不会把货币栏上方的白色卡片标签误认成数字。
        x0, _y0, x1, _y1 = _scaled_box(base, w, h, pad=2)
        band = _currency_bar_band(arr, x0, x1)
        if band is None:
            out[key] = {"value": None, "text": "", "digits": "", "confidence": None,
                        "boxes": [], "roi": [x0, 0, x1, 0], "reason": "currency_bar_not_found"}
            continue
        y0, y1 = band
        out[key] = _read_numbers(arr, (x0, y0, x1, y1))
    return out


def _currency_bar_band(rgb: np.ndarray, x0: int, x1: int):
    """在底部找到深橄榄色货币栏的上下行（实测底色 RGB≈(123,117,90)）。"""
    arr = np.asarray(rgb)
    h = arr.shape[0]
    start = int(h * 0.78)
    sub = arr[start:h, x0:x1].astype(np.int16)
    color = np.array([123, 117, 90], dtype=np.int16)
    mask = np.abs(sub - color).max(axis=2) <= 16
    flags = mask.mean(axis=1) > 0.25
    span = _longest_span(flags, max_gap=3)
    if span is None:
        return None
    top, bottom = span
    if bottom - top + 1 < 20:
        return None
    return start + top, start + bottom + 1


def currencies_ok(readings: dict) -> bool:
    return all((readings.get(k) or {}).get("value") is not None for k in ("play", "create"))
