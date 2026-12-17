"""图像识别：不依赖 opencv，用 numpy 实现归一化互相关（NCC）模板匹配。

设计要点
--------
1. 分辨率固定为 1920x1080，所以只做单尺度匹配，速度最快。
2. 匹配前把画面和模板都做 2x 降采样，运算量降到 1/16，精度足够。
3. 每次只在 ROI（感兴趣区域）里搜，而不是全屏搜——既快又避免误匹配。
4. 模板不要求"正好框住按钮"，只要是一块独特的静态图案即可，
   命中位置只用于**判断状态**；点击坐标来自 config 里标定好的固定值。
"""

from __future__ import annotations

import io
import os
import struct

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from PIL import Image


def png_bytes_to_rgb(data: bytes) -> np.ndarray:
    """adb 截屏的 PNG 字节 -> (H, W, 3) uint8。"""
    with Image.open(io.BytesIO(data)) as im:
        return np.asarray(im.convert("RGB"))


def raw_screencap_to_rgb(data: bytes) -> np.ndarray:
    """Android screencap 原始帧 -> RGB。校验头部/长度/格式，异常回退由上层决定。"""
    width, height, pixel_format, _space = struct.unpack_from("<IIII", data, 0)
    if pixel_format != 1 or not (0 < width <= 4096 and 0 < height <= 4096):
        raise ValueError(f"不支持的原始截屏格式: {width}x{height} fmt={pixel_format}")
    pixels = width * height * 4
    header = len(data) - pixels
    if header not in (12, 16):
        raise ValueError(f"原始截屏长度不符: {len(data)} bytes, expected {pixels}+12/16")
    rgba = np.frombuffer(data, dtype=np.uint8, offset=header, count=pixels).reshape(height, width, 4)
    return np.ascontiguousarray(rgba[..., :3])


def load_rgb(path: str) -> np.ndarray:
    with Image.open(path) as im:
        return np.asarray(im.convert("RGB"))


def rgb_to_gray(rgb: np.ndarray) -> np.ndarray:
    weights = np.array([0.299, 0.587, 0.114], dtype=np.float32)
    return rgb.astype(np.float32) @ weights


def _halve(arr: np.ndarray) -> np.ndarray:
    """2x2 块平均降采样。"""
    h, w = arr.shape[:2]
    h2, w2 = h - h % 2, w - w % 2
    arr = arr[:h2, :w2]
    if arr.ndim == 2:
        return arr.reshape(h2 // 2, 2, w2 // 2, 2).mean(axis=(1, 3))
    return arr.reshape(h2 // 2, 2, w2 // 2, 2, arr.shape[2]).mean(axis=(1, 3))


def ncc_map(screen: np.ndarray, tpl: np.ndarray, budget: int = 20_000_000):
    """返回整张相似度图（0..1），形状 = (H-th+1, W-tw+1)。

    按行分块计算：滑窗视图一旦整体物化成数组，内存是
    (位置数 × 模板像素)，大模板会瞬间吃掉几个 GB，所以必须分批。
    """
    th, tw = tpl.shape
    sh, sw = screen.shape
    if sh < th or sw < tw:
        return None

    tpl_c = tpl - tpl.mean()
    tpl_norm = float(np.sqrt((tpl_c ** 2).sum()))
    if tpl_norm < 1e-6:
        return None

    H, W = sh - th + 1, sw - tw + 1
    per_row = max(1, W * th * tw)
    chunk = max(1, min(H, budget // per_row))

    out = np.empty((H, W), dtype=np.float32)
    for y0 in range(0, H, chunk):
        y1 = min(H, y0 + chunk)
        block = screen[y0:y1 + th - 1]
        win = sliding_window_view(block, (th, tw))
        win_c = win - win.mean(axis=(2, 3), keepdims=True)
        num = np.tensordot(win_c, tpl_c, axes=([2, 3], [0, 1]))
        den = np.sqrt((win_c ** 2).sum(axis=(2, 3))) * tpl_norm
        out[y0:y1] = num / np.maximum(den, 1e-6)
    return out


def ncc_best(screen: np.ndarray, tpl: np.ndarray):
    """在 screen 上滑窗匹配 tpl，返回 (最高分, 中心x, 中心y)。坐标与输入同一尺度。"""
    score_map = ncc_map(screen, tpl)
    if score_map is None:
        return -1.0, None, None
    th, tw = tpl.shape
    idx = np.unravel_index(int(np.argmax(score_map)), score_map.shape)
    return float(score_map[idx]), idx[1] + tw / 2.0, idx[0] + th / 2.0


class Matcher:
    """按 config 里的模板清单加载模板，并提供带 ROI 的匹配接口。"""

    def __init__(self, template_dir: str, specs: dict, scale: int = 2):
        self.scale = scale
        self.items: dict[str, dict] = {}
        for name, spec in specs.items():
            path = os.path.join(template_dir, spec["file"])
            if not os.path.exists(path):
                raise FileNotFoundError(f"模板缺失: {path}（先运行 tools/make_templates.py）")
            gray = rgb_to_gray(load_rgb(path))
            if scale > 1:
                gray = _halve(gray)
            self.items[name] = {"gray": gray, "roi": spec.get("roi")}

    def match(self, screen_gray: np.ndarray, name: str):
        """返回 (score, (cx, cy))，坐标为原始 1920x1080 空间。"""
        item = self.items.get(name)
        if item is None:
            raise KeyError(f"未知模板 '{name}'；可用: {', '.join(self.items)}")
        screen = _halve(screen_gray) if self.scale > 1 else screen_gray

        ox = oy = 0
        roi = item["roi"]
        if roi:
            s = self.scale
            x0, y0, x1, y1 = (int(v // s) for v in roi)
            x0, y0 = max(0, x0), max(0, y0)
            x1, y1 = min(screen.shape[1], x1), min(screen.shape[0], y1)
            screen = screen[y0:y1, x0:x1]
            ox, oy = x0, y0

        score, cx, cy = ncc_best(screen, item["gray"])
        if cx is None:
            return -1.0, None
        return score, ((ox + cx) * self.scale, (oy + cy) * self.scale)

    def score_all(self, screen_gray: np.ndarray) -> dict:
        """诊断用：算出所有模板的分数。"""
        return {name: self.match(screen_gray, name)[0] for name in self.items}

    def find_all(self, screen_gray: np.ndarray, name: str, threshold: float = 0.75):
        """找出同一图案的全部命中位置（非极大值抑制），按 y 排序。

        用于探险列表这种"一屏多个相同按钮"的场景。
        """
        item = self.items[name]
        screen = _halve(screen_gray) if self.scale > 1 else screen_gray

        ox = oy = 0
        roi = item["roi"]
        if roi:
            s = self.scale
            x0, y0, x1, y1 = (int(v // s) for v in roi)
            x0, y0 = max(0, x0), max(0, y0)
            x1, y1 = min(screen.shape[1], x1), min(screen.shape[0], y1)
            screen = screen[y0:y1, x0:x1]
            ox, oy = x0, y0

        score_map = ncc_map(screen, item["gray"])
        if score_map is None:
            return []

        th, tw = item["gray"].shape
        hits = []
        work = score_map.copy()
        while True:
            idx = np.unravel_index(int(np.argmax(work)), work.shape)
            best = float(work[idx])
            if best < threshold:
                break
            hits.append(
                (
                    best,
                    ((ox + idx[1] + tw / 2.0) * self.scale,
                     (oy + idx[0] + th / 2.0) * self.scale),
                )
            )
            # 抑制同一目标附近的重复命中
            y0 = max(0, idx[0] - th // 2)
            y1 = min(work.shape[0], idx[0] + th // 2 + 1)
            x0 = max(0, idx[1] - tw // 2)
            x1 = min(work.shape[1], idx[1] + tw // 2 + 1)
            work[y0:y1, x0:x1] = -1.0

        hits.sort(key=lambda h: h[1][1])
        return hits
