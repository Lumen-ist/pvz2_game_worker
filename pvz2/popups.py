"""全局弹窗守卫。

为什么不继续按弹窗标题/固定坐标写模板
--------------------------------------
每日活动弹窗的标题、内容和数量都会变，同一个关闭按钮也会换位置、换大小：

    2026-12-16 免广告卡     奶白色 X 框约 57x48，中心约 (1613, 73)
    2026-12-16 公告         奶白色 X 框约 66x48，中心约 (1642, 91)
    2026-12-16 新手狂欢季   奶白色 X 框约 66x47，中心约 (1611, 143)

但它们是同一类控件：**暖橙色圆形底 + 奶黄色粗 X**。所以这里不再匹配弹窗内容，
只在右上方找这个视觉控件：

1. 用颜色掩码找奶黄色像素，拆连通域，筛掉文字/星星一类的小块；
2. 验证形状确实是 X：中心与四个斜向区域有笔画，四条边的中点基本为空；
3. 验证它周围确实是近圆形的暖橙色底，圆环里不能混入大量别的颜色。

找到只代表“这里有一个可点的关闭控件”。是否真的关掉，由外层状态机在点击后
重新截图判断；绝不在 unknown 画面上盲点活动图标或返回键。
"""

from __future__ import annotations

import math
import time
from dataclasses import asdict, dataclass

import numpy as np


@dataclass(frozen=True)
class CloseControl:
    """一个已通过颜色/形状/圆底校验的关闭控件（1920x1080 坐标）。"""

    x: int                    # 建议点击点：奶黄色 X 的像素质心
    y: int
    x0: int                   # X 的包围盒（不是整个弹窗）
    y0: int
    x1: int
    y1: int
    width: int
    height: int
    score: float              # 0..1，只用于候选排序/日志，不是“已关闭”的置信度
    orange_fraction: float = 0.0
    cream_fraction: float = 0.0
    ring_orange: float = 0.0
    ring_intruder: float = 0.0

    def as_dict(self) -> dict:
        return asdict(self)


def _components(mask: np.ndarray, ox: int = 0, oy: int = 0):
    """8 邻域连通域，返回 (面积, 包围盒, 质心)，坐标为原图坐标。

    只处理右上方裁剪后的掩码（约几百 KB），用 Python 集合就足够快；
    项目其余部分依然只依赖 numpy/Pillow。
    """
    ys, xs = np.nonzero(mask)
    alive = set(zip(ys.tolist(), xs.tolist()))
    out = []
    while alive:
        seed = alive.pop()
        stack = [seed]
        area = 1
        sx = seed[1]
        sy = seed[0]
        min_x = max_x = seed[1]
        min_y = max_y = seed[0]
        while stack:
            cy, cx = stack.pop()
            for dy in (-1, 0, 1):
                ny = cy + dy
                for dx in (-1, 0, 1):
                    if dx == 0 and dy == 0:
                        continue
                    nx = cx + dx
                    point = (ny, nx)
                    if point not in alive:
                        continue
                    alive.remove(point)
                    stack.append(point)
                    area += 1
                    sx += nx
                    sy += ny
                    if nx < min_x:
                        min_x = nx
                    if nx > max_x:
                        max_x = nx
                    if ny < min_y:
                        min_y = ny
                    if ny > max_y:
                        max_y = ny
        out.append(
            {
                "area": area,
                "x0": min_x + ox,
                "y0": min_y + oy,
                "x1": max_x + ox,
                "y1": max_y + oy,
                "cx": sx / area + ox,
                "cy": sy / area + oy,
            }
        )
    return out


def find_close_controls(rgb: np.ndarray) -> list[CloseControl]:
    """在当前帧找所有“暖橙圆底 + 奶黄 X”的关闭控件，按可信度降序。

    固定 1920x1080 横屏；尺寸阈值按画面宽度缩放，方便离线缩放测试。
    只扫描右半屏上方的 46%，避免把主界面其它暖色图标卷进来。
    """
    rgb = np.asarray(rgb)
    if rgb.ndim != 3 or rgb.shape[2] < 3 or rgb.shape[0] < 200 or rgb.shape[1] < 400:
        return []
    h, w = rgb.shape[:2]
    src = rgb[..., :3].astype(np.int16)
    r, g, b = src[..., 0], src[..., 1], src[..., 2]

    # 奶黄色笔画：亮、暖、饱和不高；橙底的高光 G 较低，不会被当成 X。
    cream = (
        (r >= 225)
        & (g >= 180)
        & (b >= 95)
        & ((g - b) >= 15)
        & ((r - g) <= 85)
        & ((r - b) >= 30)
    )
    # 橙/金圆形底及描边（含上半部的金黄高光和偏暗的下沿）。
    orange = (
        (r >= 120)
        & (g >= 25)
        & (g <= 225)
        & (b <= 140)
        & ((r - g) >= 18)
        & ((g - b) >= 0)
        & ((r - b) >= 65)
    )

    sx0, sx1 = int(w * 0.50), w
    sy0, sy1 = 0, int(h * 0.46)
    sub = cream[sy0:sy1, sx0:sx1]
    components = _components(sub, sx0, sy0)

    scale = min(w / 1920.0, h / 1080.0)
    inv = 1.0 / scale
    controls: list[CloseControl] = []

    for comp in components:
        area = comp["area"]
        area_n = area * inv * inv
        if not (350.0 <= area_n <= 5000.0):
            continue

        bx0, by0, bx1, by1 = comp["x0"], comp["y0"], comp["x1"], comp["y1"]
        bw, bh = bx1 - bx0 + 1, by1 - by0 + 1
        nw, nh = bw * inv, bh * inv
        if not (32.0 <= nw <= 110.0 and 25.0 <= nh <= 95.0):
            continue
        if not (0.75 <= nw / nh <= 2.0):
            continue

        fill = area / float(bw * bh)
        if not (0.50 <= fill <= 0.70):
            continue

        def occupancy(fx: float, fy: float) -> float:
            """在包围盒归一化坐标处取 5x5 窗口，检查奶黄色笔画的占比。"""
            px = int(round(bx0 + (fx + 1.0) * 0.5 * (bw - 1)))
            py = int(round(by0 + (fy + 1.0) * 0.5 * (bh - 1)))
            x_lo, x_hi = max(0, px - 2), min(w, px + 3)
            y_lo, y_hi = max(0, py - 2), min(h, py + 3)
            patch = cream[y_lo:y_hi, x_lo:x_hi]
            return float(patch.mean()) if patch.size else 0.0

        center_hits = [
            occupancy(0.0, 0.0),
            occupancy(0.2, 0.2),
            occupancy(-0.2, -0.2),
            occupancy(0.2, -0.2),
            occupancy(-0.2, 0.2),
        ]
        if float(np.mean(center_hits)) < 0.88:
            continue
        # X 的四条臂伸向四角；上下左右四条边的中点应当基本为空。
        side_mids = [
            occupancy(0.0, -0.88),
            occupancy(0.0, 0.88),
            occupancy(-0.9, 0.0),
            occupancy(0.9, 0.0),
        ]
        if float(np.mean(side_mids)) > 0.30:
            continue

        # 以 X 的包围盒中心为圆心，检查里面的暖色圆底和一圈“圆环”。
        mid_x = (bx0 + bx1) / 2.0
        mid_y = (by0 + by1) / 2.0
        radius = 0.68 * max(bw, bh * 0.85)
        inner = 0.48 * max(bw, bh)
        pad = int(math.ceil(radius)) + 1
        lx0, lx1 = max(0, int(math.floor(mid_x)) - pad), min(w, int(math.ceil(mid_x)) + pad + 1)
        ly0, ly1 = max(0, int(math.floor(mid_y)) - pad), min(h, int(math.ceil(mid_y)) + pad + 1)
        yy, xx = np.ogrid[ly0:ly1, lx0:lx1]
        rr = np.sqrt((xx - mid_x) ** 2 + (yy - mid_y) ** 2)
        disk = rr <= radius
        ring = (rr >= inner) & (rr <= radius)
        total = int(disk.sum())
        ring_total = int(ring.sum())
        if total == 0 or ring_total == 0:
            continue
        orange_patch = orange[ly0:ly1, lx0:lx1]
        cream_patch = cream[ly0:ly1, lx0:lx1]
        orange_fraction = float((orange_patch & disk).sum()) / total
        cream_fraction = float((cream_patch & disk).sum()) / total
        ring_orange = float((orange_patch & ring).sum()) / ring_total
        ring_intruder = float(((~orange_patch) & (~cream_patch) & ring).sum()) / ring_total

        if orange_fraction < 0.55 or not (0.24 <= cream_fraction <= 0.45):
            continue
        if ring_orange < 0.80 or ring_intruder > 0.12:
            continue

        quality = float(
            np.mean(
                [
                    min(1.0, ring_orange / 0.92),
                    min(1.0, orange_fraction / 0.70),
                    min(1.0, cream_fraction / 0.35),
                    float(np.mean(center_hits)),
                    1.0 - ring_intruder,
                ]
            )
        )
        controls.append(
            CloseControl(
                x=int(round(comp["cx"])),
                y=int(round(comp["cy"])),
                x0=bx0, y0=by0, x1=bx1, y1=by1,
                width=bw, height=bh,
                score=max(0.0, min(1.0, quality)),
                orange_fraction=orange_fraction,
                cream_fraction=cream_fraction,
                ring_orange=ring_orange,
                ring_intruder=ring_intruder,
            )
        )

    controls.sort(key=lambda c: (-c.score, c.y, c.x))
    return controls


def checkbox_checked(ctx) -> bool:
    """免广告卡弹窗里【今日内不再弹出】是否已勾选。"""
    s_on, _ = ctx.find("chk_on")
    s_off, _ = ctx.find("chk_off")
    return s_on > s_off


def dismiss(ctx, why: str = "弹窗", evidence: bool = True, settle_seconds: float | None = None,
            control=None) -> bool:
    """检测并点击一个弹窗关闭控件；返回是否已发出点击。

    只处理已确认的金色叉号。如果当前画面没有这种控件，返回 False，调用方
    不得据此乱点。是否真正消失仍由外层循环重新截图确认。
    """
    if control is None:
        controls = ctx.close_controls()
        if not controls:
            return False
        control = controls[0]
    adcard = ctx.find_ok("adcard_title")
    kind = "adcard" if adcard else "gold_x"
    ctx.log(
        f"  🎯 识别到关闭控件[{kind}]：X 框 "
        f"({control.x0},{control.y0})-({control.x1},{control.y1})，"
        f"点击中心 ({control.x},{control.y})，评分 {control.score:.2f}"
    )

    if adcard:
        if checkbox_checked(ctx):
            ctx.log("  【今日内不再弹出】已是勾选状态")
        else:
            ctx.tap_key("adcard_checkbox", "【今日内不再弹出】勾选框")
            if ctx.dry_run:
                return False
            time.sleep(0.4)
            # 勾选后刷新缓存；关闭按钮仍在原位，重新定位取最新帧上的控件。
            ctx.frame(force=True)
            refreshed = ctx.close_controls()
            if refreshed:
                control = min(
                    refreshed,
                    key=lambda c: abs(c.x - control.x) + abs(c.y - control.y),
                )

    if ctx.dry_run:
        ctx.log(f"  [dry-run] 本应点击关闭控件 @({control.x},{control.y})：{why}")
        return False

    if evidence:
        try:
            path = ctx.save_shot(f"popup_{kind}_before_close")
            ctx.log(f"  点击前留证：{path}")
        except Exception as exc:  # 留证失败不能阻断关闭动作
            ctx.log(f"  ⚠ 保存弹窗留证失败：{exc}")

    if not ctx.tap_xy(control.x, control.y, f"关闭{why}（{kind} 通用叉号）"):
        return False
    time.sleep(float(ctx.timing.get("action_wait", 2.0)) if settle_seconds is None else settle_seconds)
    return True


def dismiss_all(ctx, why: str = "弹窗", max_count: int = 4) -> int:
    """连续清掉当前可见的一叠弹窗，返回实际发出的点击数。

    用于领奖等已知会连续弹提示的场景；open_game 的启动守卫另有更严格的
    “点击后画面是否变化 / 是否稳定主界面”校验。
    """
    count = 0
    while count < max_count and dismiss(ctx, why):
        count += 1
    return count
