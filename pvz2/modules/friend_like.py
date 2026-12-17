"""模块 2：好友一键点赞。

路径：主界面 ->【日常】->【好友】->【一键点赞！】

几个实测踩出来的细节：
1. 好友面板的 × 在 (1568,136)，和公告/签到面板的 (1628,91) 不是同一个位置/素材，
   所以单独配坐标 friend_close。
2. 【一键点赞】紧贴底部导航条，盲点容易误触【日常】/【竞技】，
   所以用模板匹配定位再点（tap_template）。
3. 幂等判断**不能用模板匹配**：点赞前后按钮形状完全一样，只是金色变灰，
   而灰度 NCC 对亮度不敏感，两态都匹配到 1.00。改看金色像素数：
   可点约 8356，已点约 0。
"""

from __future__ import annotations

import time

from ..colorops import golden_pixels
from ..module import Module, register
from ..popups import dismiss

# 底部【一键点赞】按钮所在区域（实测）
LIKE_BTN_BOX = {"x0": 1150, "y0": 960, "x1": 1470, "y1": 1050}
GOLD_AVAILABLE = 500  # 金色像素低于此值视为"已点过"


@register
class FriendLike(Module):
    name = "friend_like"
    title = "好友一键点赞"
    requires_home = True

    def _gold(self) -> int:
        self.ctx.frame(force=True)
        return golden_pixels(self.ctx.rgb(), LIKE_BTN_BOX)

    def run(self) -> bool:
        ctx = self.ctx

        # 1) 打开【日常】面板
        ctx.tap_key("home_daily", "打开【日常】面板")
        if not ctx.wait_for("daily_anchor", timeout=4.0):
            ctx.log("  ⚠ 日常面板未打开")
            ctx.save_shot("friend_no_daily")
            return False
        ctx.log("  日常面板已打开")

        # 2) 进入【好友】
        if not ctx.tap_template("daily_friend", "【好友】入口"):
            return False
        if not ctx.wait_for("friend_anchor", timeout=4.0):
            ctx.log("  ⚠ 好友面板未打开")
            ctx.save_shot("friend_no_panel")
            return False
        ctx.log("  好友面板已打开")

        # 3) 幂等判断
        gold_before = self._gold()
        ctx.log(f"  按钮金色像素={gold_before}（可点阈值 {GOLD_AVAILABLE}）")
        if gold_before < GOLD_AVAILABLE:
            ctx.log("  ✅ 今天已点过赞（按钮已变灰），跳过")
            ctx.save_shot("friend_already_liked")
            ctx.tap_key("friend_close", "关闭好友面板")
            time.sleep(1.2)
            return True

        # 4) 一键点赞
        ctx.save_shot("friend_before_like")
        if not ctx.tap_template("friend_like_btn", "【一键点赞】"):
            return False
        time.sleep(1.5)
        for _ in range(2):
            if dismiss(ctx, "点赞提示"):
                time.sleep(0.8)

        # 5) 校验：金色像素应大幅下降，否则视为没点成功
        gold_after = self._gold()
        path = ctx.save_shot("friend_after_like")
        ctx.log(f"  点赞后金色像素={gold_after}，截图：{path}")
        if gold_after >= GOLD_AVAILABLE:
            ctx.log("  ⚠ 按钮未变灰，点赞可能未生效")
            ctx.tap_key("friend_close", "关闭好友面板")
            return False
        ctx.log("  ✅ 点赞成功（按钮已变灰）")

        ctx.tap_key("friend_close", "关闭好友面板")
        time.sleep(1.2)
        return True
