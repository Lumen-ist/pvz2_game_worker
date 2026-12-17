"""按用户勾选执行植物探险的安全执行器。

一次只处理一个明确选择的可开始项目，原子步骤：
1. 切到该页签，滚到能看见该项的顶部/底部页，用模板找到紫色【开始】的真实中心；
2. 点击行内【开始】——不是绿色“+”（买次数），也不是立即完成/中止；
3. 等配置弹窗出现；点击紫色【自动选择】；
4. 确认左下自动选择已变灰、底部【开始探险】已变紫，才允许最后点击；
5. 等回列表后重新识别，确认目标行已经是“探险中”，才把状态写成 exploring。

任何一步不符合预期都会停止；若停止时还在配置弹窗，会点通用金色 X 取消，
不会点灰色的禁用按钮或猜测坐标。
"""

from __future__ import annotations

import math
import time

import numpy as np

from ..errors import StepError
from ..vision import rgb_to_gray
from .navigator import AdventureUI
from .vision import SLOT_Y, parse_page

AUTO_ROI = (350, 945, 560, 1030)
GO_ROI = (790, 970, 1130, 1070)


def _button_stats(rgb: np.ndarray, box: tuple[int, int, int, int]) -> dict:
    x0, y0, x1, y1 = box
    reg = rgb[y0:y1, x0:x1].astype(np.int16)
    r, g, b = reg[..., 0], reg[..., 1], reg[..., 2]
    purple = (b > 130) & ((b - g) > 45) & ((r - g) > 15) & (r > 80)
    frac = float(purple.mean())
    if purple.any():
        ys, xs = np.where(purple)
        cx, cy = float(xs.mean()) + x0, float(ys.mean()) + y0
    else:
        cx, cy = None, None
    return {"purple_fraction": frac, "x": cx, "y": cy}


def dialog_buttons(rgb: np.ndarray) -> dict:
    """返回配置弹窗的两个关键按钮状态。只基于颜色，不依赖中文 OCR。"""
    return {"auto": _button_stats(rgb, AUTO_ROI), "go": _button_stats(rgb, GO_ROI)}


def _is_dialog(ctx, rgb=None) -> bool:
    if rgb is None:
        rgb = ctx.rgb()
    score, _ = ctx.matcher.match(rgb_to_gray(rgb), "adv_auto")
    return float(score) >= 0.78


def _wait_dialog(ctx, ui: AdventureUI, timeout=4.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rgb = ui.frame()
        if _is_dialog(ctx, rgb):
            return rgb
        time.sleep(0.25)
    return None


def _close_dialog_safely(ui: AdventureUI, why="取消未确认的探险配置"):
    try:
        if ui.close_dialog_or_panel(why):
            ui.log("  [探险执行] 已点金色 X 取消配置，不会开始探险")
            return True
    except Exception:
        pass
    return False


def _target_location(catalog: dict, item_id: str) -> dict:
    items = sorted(catalog["items"], key=lambda x: x["ordinal"])
    target = next(x for x in items if x["id"] == item_id)
    siblings = sorted([x for x in items if x["tab"] == target["tab"]], key=lambda x: x["ordinal"])
    pos = siblings.index(target)
    n = len(siblings)
    use_bottom = pos >= 3
    if use_bottom:
        slot = pos - (n - 3)
    else:
        slot = pos
    return {"item": target, "pos": pos, "count": n, "use_bottom": use_bottom, "slot": slot}


def _locate_target_row(ctx, ui: AdventureUI, catalog: dict, item_id: str):
    loc = _target_location(catalog, item_id)
    ui.select_tab(loc["item"]["tab"])
    if loc["use_bottom"]:
        ui.list_bottom()
    else:
        ui.list_top()
    page = parse_page(ui.frame(), ctx.matcher, ctx.threshold)
    row = page.rows[loc["slot"]]
    if row.status != "available":
        raise StepError(
            f"{item_id} 当前识别为「{row.status}」，不是可开始，已停止。"
        )
    ev = row.evidence or {}
    if ev.get("template") != "adv_start" or "x" not in ev:
        raise StepError(f"{item_id} 未定位到紫色【开始】目标（{ev}）")
    loc.update({"x": float(ev["x"]), "y": float(ev["y"]), "row": row})
    return loc


def execute_one(ctx, ui: AdventureUI, catalog: dict, item_id: str, rt=None) -> dict:
    """执行一个用户勾选的可开始项目；成功后返回证据，不直接改数据库。"""
    def check():
        if rt is not None:
            rt.check_cancel()

    target = next((x for x in catalog["items"] if x["id"] == item_id), None)
    if target is None:
        raise StepError(f"名录不存在项目 {item_id}")
    title = target.get("title") or f"{target['id']}（{target['world_id']}占位）"
    check()
    # 开始前如果不在探险面板，先经主界面打开；不盲点其它页面。
    ui.ensure_open()
    loc = _locate_target_row(ctx, ui, catalog, item_id)
    if rt is not None:
        rt.log(
            f"定位成功：{item_id} {title}（第{loc['item']['tab']}页签，"
            f"{'底屏' if loc['use_bottom'] else '顶屏'}第{loc['slot'] + 1}行）→【开始】@({loc['x']:.0f},{loc['y']:.0f})",
            data={"item_id": item_id, "x": loc["x"], "y": loc["y"]},
        )
    check()
    # 坐标来自本帧 adv_start 模板的真实命中。旧 blocklist 用大矩形保护“中止/立即完成”，
    # 会与同一列下方的【开始】重叠，所以只对这个已确认目标显式豁免坐标矩形检查。
    if not ui.tap(loc["x"], loc["y"], f"选择{title}的【开始】", check_guard=False):
        raise StepError("【开始】点击未发出")
    rgb = _wait_dialog(ctx, ui, timeout=4.5)
    if rgb is None:
        shot = ctx.save_shot("adv_dialog_not_open")
        raise StepError(f"点了{title}的【开始】后没有出现配置弹窗；已停止。现场：{shot}")

    try:
        stats = dialog_buttons(rgb)
        if rt is not None:
            rt.log(
                f"配置弹窗已打开：自动选择紫色占比 {stats['auto']['purple_fraction']:.2f}，"
                f"开始探险紫色占比 {stats['go']['purple_fraction']:.2f}"
            )
        # 优先看【自动选择】：弹窗淡入的最初几帧，底层列表的紫色按钮可能短暂映进
        # “开始探险”的 ROI，所以不能单凭开始区出现紫色就认为已经自动选好。
        if stats["auto"]["purple_fraction"] < 0.25 and stats["go"]["purple_fraction"] < 0.25:
            # 给动画一点时间再取一帧
            time.sleep(0.45)
            rgb = ui.frame()
            stats = dialog_buttons(rgb)
        if stats["auto"]["purple_fraction"] >= 0.25:
            # 自动选择还是亮的紫色：必须由我们点它。
            check()
            ax, ay = int(round(stats["auto"]["x"])), int(round(stats["auto"]["y"]))
            if not ui.tap(ax, ay, "【自动选择】"):
                raise StepError("【自动选择】点击未发出")
            if rt is not None:
                rt.log(f"已点击【自动选择】@({ax},{ay})，等待开始按钮变紫 ...")

            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline:
                time.sleep(0.35)
                rgb = ui.frame()
                stats = dialog_buttons(rgb)
                if stats["go"]["purple_fraction"] >= 0.25 and stats["auto"]["purple_fraction"] < 0.15:
                    break
            else:
                shot = ctx.save_shot("adv_go_not_active")
                raise StepError(
                    "点击自动选择后，【开始探险】没有变成可点击的紫色；未执行开始。"
                    f" 自动紫占比={stats['auto']['purple_fraction']:.2f}，"
                    f"开始紫占比={stats['go']['purple_fraction']:.2f}；现场：{shot}"
                )
        elif stats["go"]["purple_fraction"] < 0.25:
            shot = ctx.save_shot("adv_auto_not_purple")
            raise StepError(f"自动选择按钮不是可点的紫色（画面占比过低）；未开始。现场：{shot}")

        # 最终闸门：只有已确认自动选择完成（自动灰、开始紫）才允许点击。
        rgb = ui.frame()
        stats = dialog_buttons(rgb)
        auto_p, go_p = stats["auto"]["purple_fraction"], stats["go"]["purple_fraction"]
        if auto_p >= 0.15 or go_p < 0.25:
            shot = ctx.save_shot("adv_final_gate_refused")
            raise StepError(
                f"最终点击闸门拒绝：自动选择紫色={auto_p:.2f}，开始探险紫色={go_p:.2f}；"
                f"未点开始。现场：{shot}"
            )
        check()
        gx, gy = int(round(stats["go"]["x"])), int(round(stats["go"]["y"]))
        try:
            evidence = ctx.save_shot("adv_before_confirm_start")
            if rt is not None:
                rt.log(f"留证（已自动选择、待确认）：{evidence}")
        except Exception:
            pass
        if not ui.tap(gx, gy, f"【开始探险】确认：{title}"):
            raise StepError("【开始探险】点击未发出")
        if rt is not None:
            rt.log(f"已点击紫色【开始探险】@({gx},{gy})，等待返回列表并核验状态 ...", level="success")

        # 等游戏返回列表；若出现独立的提示弹窗（有金色 X 且不再是配置弹窗），只关弹窗。
        deadline = time.monotonic() + 6.0
        back = False
        while time.monotonic() < deadline:
            time.sleep(0.45)
            rgb = ui.frame()
            if _is_dialog(ctx, rgb):
                continue
            # 此时不在配置弹窗：如果通用控件出现且探险标题没有露出，可能是结果提示弹窗。
            try:
                if ui.score("adv_anchor") >= 0.78:
                    back = True
                    break
            except Exception:
                pass
            try:
                if ctx.close_controls():
                    ctx.log("  [探险执行] 检测到结果提示弹窗，仅关闭提示")
                    from ..popups import dismiss

                    dismiss(ctx, "探险开始后的提示")
                    continue
            except Exception:
                pass
        if not back:
            shot = ctx.save_shot("adv_not_back_after_confirm")
            raise StepError(f"已点【开始探险】，但 6 秒内未回到探险列表，需人工核验；现场：{shot}")

        # 重新解析当前页，必须看到目标卡位从 available 变成 exploring。
        time.sleep(0.8)
        page = parse_page(ui.frame(), ctx.matcher, ctx.threshold)
        row_after = page.rows[loc["slot"]]
        if row_after.status != "exploring":
            time.sleep(1.0)
            page = parse_page(ui.frame(), ctx.matcher, ctx.threshold)
            row_after = page.rows[loc["slot"]]
        if row_after.status != "exploring":
            shot = ctx.save_shot("adv_state_not_exploring")
            raise StepError(
                f"已发出开始点击，但目标行复检为 {row_after.status} 而不是 exploring；"
                f"不写成功状态，请以屏幕为准。现场：{shot}"
            )
        try:
            after_shot = ctx.save_shot("adv_started_verified")
        except Exception:
            after_shot = ""
        return {
            "item_id": item_id,
            "title": title,
            "status_after": "exploring",
            "clicked_start": [loc["x"], loc["y"]],
            "auto_selected": True,
            "confirmed_button": [gx, gy],
            "verified_by": "列表目标行重新识别为 exploring",
            "evidence_before_confirm": evidence if "evidence" in locals() else "",
            "evidence_after": after_shot,
        }
    except Exception:
        # 失败/取消时若还停在配置弹窗，只点通用金色 X 退出；开始按钮若已经最终点击成功并回列表，
        # 这里不会误点列表（close_dialog_or_panel 在列表也检测到金色X，所以先排除面板）。
        try:
            if _is_dialog(ctx, ui.frame()):
                _close_dialog_safely(ui)
        except Exception:
            pass
        raise
