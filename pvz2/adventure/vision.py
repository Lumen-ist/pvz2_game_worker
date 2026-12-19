"""植物探险面板的纯视觉解析（不依赖点击）。

实测布局（1920×1080）：
    左侧世界页签，可上下滚动；
    右侧列表每次稳定显示 3 行。无论总条目是 3/4/5/6，行都落在三个纵向卡位：
        槽位 0 / 1 / 2 ≈ y 442 / 680 / 918
    不同状态用不同控件表达：
        可开始   adv_start 紫色【开始】按钮；
        探险中   行右侧鲜绿色【中止】按钮（右侧红条“探险中”在更上方，不用于定位）；
        探险完成 adv_done 金色“探险完成”横幅；
        次数耗尽 adv_empty 大字“探险次数耗尽”；
        未解锁   没有开始/中止/完成/耗尽控件，只剩白字+红字“通关…困难模式后开启”。

因此先找每行的状态控件，再吸附到三个卡位。未解锁行单独用红字像素特征确认；
若以后出现全新状态且无特征，返回 unknown，调用方不会把它当成可探险。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .attempts import analyze_remaining_attempts

SLOT_Y = (442, 682, 920)


@dataclass
class RowObservation:
    slot: int
    status: str
    confidence: float = 0.0
    evidence: dict = field(default_factory=dict)
    remaining_attempts: int | None = None

    def as_dict(self) -> dict:
        return {
            "slot": self.slot,
            "status": self.status,
            "confidence": round(float(self.confidence), 3),
            "evidence": self.evidence,
            "remaining_attempts": self.remaining_attempts,
        }


@dataclass
class PageObservation:
    rows: list[RowObservation]
    idle_squads: int | None = None
    total_squads: int | None = None
    raw: dict = field(default_factory=dict)


def _nearest_slot(y: float) -> tuple[int, int]:
    distances = [abs(y - c) for c in SLOT_Y]
    slot = int(np.argmin(distances))
    return slot, int(round(min(distances)))


def _green_bands(rgb: np.ndarray) -> list[tuple[int, int, int]]:
    """右侧鲜绿色【中止】按钮的纵向色带。"""
    h, w = rgb.shape[:2]
    r = rgb[..., 0].astype(np.int16)
    g = rgb[..., 1].astype(np.int16)
    b = rgb[..., 2].astype(np.int16)
    mask = (g > 150) & (r < 110) & (b < 140) & ((g - r) > 80)
    x0, x1 = int(w * 1300 / 1920), int(w * 1580 / 1920)
    counts = mask[:, x0:x1].sum(axis=1)
    ys = np.where(counts > max(18, int(25 * w / 1920)))[0]
    out = []
    if len(ys) == 0:
        return out
    start = prev = int(ys[0])
    for y in ys[1:]:
        y = int(y)
        if y - prev > 4:
            out.append((start, prev, int(counts[start:prev + 1].max())))
            start = y
        prev = y
    out.append((start, prev, int(counts[start:prev + 1].max())))
    # 实测【中止】按钮高约 42px，每行峰值绿色像素 > 150。背景零星绿色远小于此。
    return [(a, b, int(mx)) for a, b, mx in out if 22 <= b - a + 1 <= 75 and mx >= int(95 * w / 1920)]


def _red_text_pixels(rgb: np.ndarray, center_y: int) -> int:
    h, w = rgb.shape[:2]
    x0, x1 = int(w * 580 / 1920), int(w * 1320 / 1920)
    y0, y1 = max(0, center_y - 105), min(h, center_y + 105)
    reg = rgb[y0:y1, x0:x1].astype(np.int16)
    r, g, b = reg[..., 0], reg[..., 1], reg[..., 2]
    mask = (r > 160) & (g < 110) & (b < 125) & ((r - g) > 85)
    return int(mask.sum())


def parse_page(rgb: np.ndarray, matcher, threshold: float = 0.75) -> PageObservation:
    """解析一页（恰好 3 个纵向卡位）的状态。不读写外部状态。"""
    rgb = np.asarray(rgb)
    gray = rgb[..., :3].astype(np.float32) @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    h, w = gray.shape
    if (w, h) != (1920, 1080):
        raise ValueError(f"探险解析只支持 1920x1080，当前 {w}x{h}")

    found: dict[int, RowObservation] = {}
    debug = {}

    def add(slot: int, status: str, conf: float, ev: dict):
        # 理论上每行只有一个状态控件；若图像误命中，优先更具体的完成/进行中。
        priority = {"completed": 5, "exploring": 4, "available": 3, "exhausted": 2, "unknown": 1}
        old = found.get(slot)
        if old is None or priority[status] > priority[old.status]:
            found[slot] = RowObservation(slot, status, conf, ev)

    for name, status in (("adv_start", "available"), ("adv_done", "completed"), ("adv_empty", "exhausted")):
        hits = matcher.find_all(gray, name, threshold)
        debug[name] = [{"score": round(float(s), 3), "x": round(float(x), 1), "y": round(float(y), 1)} for s, (x, y) in hits]
        for score, (x, y) in hits:
            slot, dy = _nearest_slot(float(y))
            if dy <= 135:  # empty/done 文字中心比按钮中心略靠上，实测最大约 111
                add(slot, status, float(score), {"template": name, "x": round(float(x), 1), "y": round(float(y), 1)})

    bands = _green_bands(rgb)
    debug["stop_green"] = [{"y0": a, "y1": b, "peak": mx, "center": (a + b) / 2} for a, b, mx in bands]
    for a, b, peak in bands:
        center_y = (a + b) / 2
        slot, dy = _nearest_slot(center_y)
        if dy <= 90:
            add(slot, "exploring", min(1.0, peak / 175.0), {"green_stop_button": [a, b, peak]})

    # 缺席的卡位：通过白/红提示文字确认是否未解锁；否则诚实标 unknown。
    for slot in range(3):
        if slot in found:
            continue
        red_px = _red_text_pixels(rgb, SLOT_Y[slot])
        debug[f"missing_slot_{slot}_red"] = red_px
        if red_px >= 350:
            found[slot] = RowObservation(slot, "locked", 0.86, {"red_notice_pixels": red_px})
        else:
            found[slot] = RowObservation(slot, "unknown", 0.0, {"red_notice_pixels": red_px})

    idle, total = read_squads(rgb)
    # 次数必须来自当前这行字面值。读不清/不在已知字形范围返回None，上层保留旧值，
    # 不能继续用“领奖就本地减一”的猜测覆盖跨日恢复后的真实次数。
    for slot, row in found.items():
        ocr = analyze_remaining_attempts(rgb, slot)
        debug[f"attempts_{slot}"] = ocr
        if row.status in ("available", "exploring", "completed") and ocr.get("value") is not None:
            row.remaining_attempts = int(ocr["value"])
            row.evidence = dict(row.evidence or {})
            row.evidence["remaining_attempts_ocr"] = ocr
        elif row.status == "exhausted":
            # “探险次数耗尽”没有可读数字，但语义确定就是0次，不是未知。
            row.remaining_attempts = 0
    return PageObservation(
        rows=[found[i] for i in range(3)],
        idle_squads=idle,
        total_squads=total,
        raw=debug,
    )


def read_squads(rgb: np.ndarray) -> tuple[int | None, int | None]:
    """可选：从右上角棕色文字读取空闲小队 A/B。

    为避免把 OCR 误读当真，默认先返回 None；有可靠模板后再填。调用方会在
    None 时保留上一次的权威值/本地预测值。
    """
    return None, None


def merge_pages(top: PageObservation, bottom: PageObservation, total_items: int) -> list[RowObservation]:
    """把顶部三行与底部三行合并成从左到右（从上到下）的完整项目状态。

    例：5 项 → top=[1,2,3], bottom=[3,4,5]，重叠 1 项；
        4 项 → top=[1,2,3], bottom=[2,3,4]，重叠 2 项；
        6 项 → top=[1,2,3], bottom=[4,5,6]，重叠 0 项；
        3 项 → bottom 与 top 相同，重叠 3 项。
    页内槽位顺序与全局列表顺序一致。重叠项优先取 top 的观测（同一屏更完整）。
    """
    top_statuses = [r.status for r in top.rows]
    bottom_statuses = [r.status for r in bottom.rows]
    if total_items == 3:
        merged = list(top_statuses)
    elif total_items == 4:
        merged = top_statuses + bottom_statuses[2:]
    elif total_items == 5:
        merged = top_statuses + bottom_statuses[2:]
    elif total_items == 6:
        merged = top_statuses + bottom_statuses
    else:
        raise ValueError(f"不支持的条目数 {total_items}")
    # 上面 4/5 的 bottom 后段：总项数 n 的 bottom 覆盖最后3项；
    # 需要附加的是索引 >=3 的项，即 bottom 的 [3-(n-3):] = [6-n:]。
    if total_items in (4, 5):
        merged = top_statuses + bottom_statuses[6 - total_items:]
    if len(merged) != total_items:
        raise ValueError(f"合并后数量 {len(merged)} != {total_items}")
    out = []
    for idx, status in enumerate(merged):
        src = top.rows[idx] if idx < 3 else bottom.rows[idx - (total_items - 3)]
        # 重叠项用 top 观测；上面 src 对 idx<3 正确。
        out.append(RowObservation(idx, status, src.confidence, src.evidence, src.remaining_attempts))
    return out
