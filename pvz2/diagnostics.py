"""诊断：单帧识别，不动手，输出所有模板分数并保存标注截图。"""

from __future__ import annotations

from .states import classify


def diagnose(ctx):
    gray = ctx.frame(force=True)
    ctx.check_resolution(gray)
    rgb = ctx.rgb()
    controls = ctx.close_controls()

    rows = []
    for name in ctx.matcher.items:
        score, center = ctx.matcher.match(gray, name)
        rows.append((name, score, center))

    state, _ = classify(ctx.matcher, gray, ctx.threshold, rgb=rgb)

    ctx.log("=" * 62)
    ctx.log(f"当前判定状态：{state}")
    ctx.log(f"阈值：{ctx.threshold}")
    ctx.log("-" * 62)
    ctx.log(f"{'模板':<16}{'得分':>8}   命中位置")
    for name, score, center in sorted(rows, key=lambda r: -r[1]):
        pos = f"({center[0]:.0f}, {center[1]:.0f})" if center else "-"
        flag = "  ← 命中" if score >= ctx.threshold else ""
        ctx.log(f"{name:<16}{score:>8.3f}   {pos}{flag}")
    ctx.log("-" * 62)
    ctx.log("通用金色关闭控件（与弹窗标题无关）：")
    if controls:
        for c in controls:
            ctx.log(
                f"  X 框 ({c.x0},{c.y0})-({c.x1},{c.y1})，中心 ({c.x},{c.y})，"
                f"评分 {c.score:.3f}，橙底 {c.orange_fraction:.2f}，"
                f"圆环橙 {c.ring_orange:.2f}，圆环杂色 {c.ring_intruder:.2f}"
            )
    else:
        ctx.log("  未发现")
    ctx.log("=" * 62)

    path = ctx.save_shot(f"diagnose_{state}")
    _annotate(ctx, rows, state, path, controls)
    return state


def _annotate(ctx, rows, state, path, controls=()):
    from PIL import Image, ImageDraw

    img = Image.fromarray(ctx.rgb())
    draw = ImageDraw.Draw(img)
    for c in controls:
        draw.rectangle((c.x0, c.y0, c.x1, c.y1), outline=(0, 0, 255), width=3)
        draw.ellipse((c.x - 7, c.y - 7, c.x + 7, c.y + 7), outline=(0, 0, 255), width=3)
        draw.text((max(0, c.x0), c.y1 + 5), f"close {c.x},{c.y} ({c.score:.2f})", fill=(0, 0, 255))
    for name, score, center in rows:
        roi = ctx.cfg["templates"][name].get("roi")
        hit = score >= ctx.threshold
        color = (0, 255, 0) if hit else (255, 60, 60)
        if roi:
            draw.rectangle(roi, outline=color, width=2)
        if center:
            cx, cy = center
            draw.ellipse([cx - 6, cy - 6, cx + 6, cy + 6], outline=color, width=2)
            if roi:
                draw.text((roi[0] + 4, max(0, roi[1] - 14)), f"{name} {score:.2f}", fill=color)
    draw.text((12, 12), f"state={state}", fill=(255, 255, 0))
    img.save(path)
    ctx.log(f"标注截图：{path}")
