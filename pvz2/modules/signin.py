"""模块 1：每日签到。

面板结构（实测 2026-11）：
    - 「X月签到奖励」，4 列 × 3 行可见，整页可上下滚动
    - 格子按 1..31 日期排，已领的盖绿勾
    - 打开面板时自动滚到「今天」那格，该格有绿色高亮描边
    - 右下角「已累计登录 N 天」

判定逻辑（不数格子、不读文字，只认绿框）：
    找绿框 -> 框内有没有绿勾？
        有  -> 今日已签，直接退出（幂等）
        没有 -> 点框中心领取，然后反复点右上角 × 关掉奖励弹窗，再复查绿勾

安全策略：
    领取过程中**只点右上角 ×**，绝不点面板中间的【领取】【购买】【看广告】之类，
    避免误触付费。如果奖励需要点中间按钮才能拿到，本版会领不到——
    宁可领不到，不可乱点。
"""

from __future__ import annotations

import time

from ..colorops import bright_green_mask, center, find_frame, find_mark_inside
from ..module import Module, register

# 格子区域（排除顶部标题、底部文字和面板外的绿色背景）
GRID = {"x0": 350, "x1": 1520, "y0": 150, "y1": 900}


@register
class SignIn(Module):
    name = "signin"
    title = "每日签到"
    requires_home = True

    # ---------------------------------------------------------------- 内部

    def _analyze(self):
        """返回 (绿框, 绿勾)。绿框为 None 表示没找到"今天"那格。"""
        ctx = self.ctx
        ctx.frame(force=True)
        mask = bright_green_mask(ctx.rgb())
        keep = mask[GRID["y0"]:GRID["y1"], GRID["x0"]:GRID["x1"]]
        offset = (GRID["x0"], GRID["y0"])

        frame = find_frame(keep)
        if frame is None:
            return None, None
        frame = {
            "area": frame["area"],
            "x0": frame["x0"] + offset[0], "y0": frame["y0"] + offset[1],
            "x1": frame["x1"] + offset[0], "y1": frame["y1"] + offset[1],
        }
        # 在绝对坐标上重新找框内的勾
        mark = find_mark_inside(bright_green_mask(ctx.rgb()), frame)
        return frame, mark

    def _open_panel(self) -> bool:
        ctx = self.ctx
        ctx.tap_key("home_signin", "打开【签到】面板")
        return ctx.wait_for("signin_anchor", timeout=4.0)

    # ---------------------------------------------------------------- 主流程

    def run(self) -> bool:
        ctx = self.ctx
        if not self._open_panel():
            ctx.log("  ⚠ 未识别到签到面板")
            return False

        frame, mark = None, None
        for attempt in range(5):
            frame, mark = self._analyze()
            if frame is not None:
                break
            ctx.log(f"  未找到今日高亮格，重试 {attempt + 1}/5")
            time.sleep(0.6)

        if frame is None:
            ctx.log("  ⚠ 找不到『今天』那一格，放弃（不猜、不乱点）")
            ctx.save_shot("signin_no_frame")
            return False

        cx, cy = center(frame)
        ctx.log(
            f"  今日格子 ({frame['x0']},{frame['y0']})-({frame['x1']},{frame['y1']})"
            f" 中心 ({cx},{cy})"
        )

        if mark is not None:
            ctx.log("  ✅ 今日已签到（格子已有绿勾），跳过领取")
            return True

        ctx.log("  今日未签到，开始领取")
        ctx.tap_xy(cx, cy, "签到：今天那一格")
        time.sleep(1.5)

        # 保守领取：只点右上角 ×，最多 4 次
        for i in range(4):
            ctx.tap_key("popup_close", f"关闭奖励弹窗（第 {i + 1} 次）")
            time.sleep(1.2)
            frame2, mark2 = self._analyze()
            if mark2 is not None:
                ctx.log("  ✅ 签到成功，已确认绿勾出现")
                return True
            if frame2 is None:
                # 面板都被关掉了，说明领取流程走完了
                ctx.log("  面板已关闭，视为领取完成")
                return True

        ctx.log("  ⚠ 绿勾未出现，可能奖励需要点面板内按钮（本版不点），请人工确认")
        ctx.save_shot("signin_unconfirmed")
        return False
