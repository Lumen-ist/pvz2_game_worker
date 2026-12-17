"""模块 4：竞技 ->【创意庭院】进出一趟。

任务只需要"进入创意庭院待一会儿"（日常任务里有这类"逛一逛"的条目），
不用玩关卡。所以整个流程就四步：

    主界面 ->【竞技】(底部奖杯) -> 竞技面板 ->【创意庭院】-> 创作关卡
           -> 原地停 5s -> 点右上角 × -> 回主界面

实测要点：
1. 【竞技】点下去不是跳新页面，而是在主界面上弹一个矮面板。
   面板没有 ×，点面板外的空白处才收起；而且面板很矮，
   左上角【签到】仍然露在外面 —— 所以必须给面板加锚点（arena_anchor），
   否则会被状态分类误判成主界面。
2. 面板里【创意庭院】带「内测」角标，整个格子都可点：
   点图标、点文字都行，所以直接用模板命中位置去点。
3. 【创作关卡】页里的卡片一张都不碰：不确定点进去是进关卡还是购买，
   不做验证，只点右上角的 ×（位置固定，cy_close）。
4. 退出后游戏会盖一层变暗的过场（约 2~4s），要等它过去再算回到主界面。
"""

from __future__ import annotations

import time

from ..module import Module, register


@register
class CreativeCourtyard(Module):
    name = "courtyard"
    title = "创意庭院（竞技）"
    requires_home = True

    # ------------------------------------------------------------ 进

    def _open_arena(self) -> bool:
        ctx = self.ctx
        # 底部导航按钮偶发吞点击，重试两次
        for _ in range(2):
            if ctx.find_ok("arena_anchor"):
                return True
            ctx.tap_key("home_arena", "打开【竞技】面板")
            if ctx.wait_for("arena_anchor", timeout=4.0):
                return True
        return False

    def _enter(self) -> bool:
        ctx = self.ctx
        if not ctx.tap_template("arena_courtyard", "【创意庭院】入口"):
            return False
        if ctx.wait_for("cy_anchor", timeout=8.0):
            return True

        # 没进去：多半是点击被弹窗吃掉了。先清弹窗，确认还在竞技面板上再试一次。
        # 已离开竞技面板就绝不重试 —— 那时画面可能是关卡列表，盲点会点进关卡。
        from ..popups import dismiss

        if ctx.close_controls():
            dismiss(ctx, "竞技面板上的弹窗")
            time.sleep(0.8)
        if not ctx.find_ok("arena_anchor") or not ctx.find_ok("arena_courtyard"):
            return False
        ctx.log("  （重试）再点一次【创意庭院】")
        if not ctx.tap_template("arena_courtyard", "【创意庭院】入口（重试）"):
            return False
        return ctx.wait_for("cy_anchor", timeout=8.0)

    # ------------------------------------------------------------ 出

    def _exit(self, tries: int) -> bool:
        ctx = self.ctx
        for i in range(tries):
            if not ctx.find_ok("cy_anchor"):
                return True
            ctx.tap_key("cy_close", f"退出【创意庭院】（第 {i + 1} 次）")
            time.sleep(1.6)
        return not ctx.find_ok("cy_anchor")

    def _back_home(self) -> bool:
        ctx = self.ctx
        # 退出后先盖一层"黑罩子"过场（加载遮罩 + 小菊花 + 底部小贴士）：
        # 此时左上角【签到】还看得见，模板照样命中，光靠 home_signin 会误判成"已回主界面"。
        # 实测整屏灰度均值：过场 ≈31，主界面 ≈113，所以用亮度当第二道闸。
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            gray = ctx.frame(force=True)
            if ctx.find_ok("cy_anchor"):
                time.sleep(0.5)
                continue
            if float(gray.mean()) > 75.0 and ctx.find_ok("home_signin"):
                time.sleep(1.0)  # 过场动画收尾
                return not ctx.find_ok("cy_anchor") and ctx.find_ok("home_signin")
            time.sleep(0.5)
        return ctx.go_home(tries=3)

    # ------------------------------------------------------------ 主流程

    def run(self) -> bool:
        ctx = self.ctx
        cfg = ctx.cfg.get("courtyard", {})
        dwell = float(cfg.get("dwell_seconds", 5))
        exit_tries = int(cfg.get("exit_tries", 3))

        if not self._open_arena():
            ctx.log("  ⚠ 竞技面板未打开")
            ctx.save_shot("arena_no_panel")
            return False
        ctx.log("  竞技面板已打开")

        if not self._enter():
            ctx.log("  ⚠ 没能进入创意庭院（内测关闭 / 网络慢 / 点击被吞）")
            ctx.save_shot("cy_not_open")
            # 只在确实还停在面板上时才去收——主界面状态下不能盲点，
            # 通用关闭点会压在【聚宝盆】等活动图标上。
            from ..states import classify

            gray = ctx.frame(force=True)
            state, _ = classify(ctx.matcher, gray, ctx.threshold, rgb=ctx.rgb())
            if state == "panel":
                ctx.close_panel(0)
            return False

        ctx.log(f"  ✅ 已进入创意庭院，停留 {dwell:.0f}s")
        entered_shot = ctx.save_shot("cy_entered")
        time.sleep(dwell)

        if not self._exit(exit_tries):
            ctx.log("  ⚠ 点了 × 但还在创意庭院里")
            ctx.save_shot("cy_still_open")
            return False

        if not self._back_home():
            ctx.log("  ⚠ 退出了创意庭院，但没回到主界面")
            ctx.save_shot("cy_no_home")
            return False

        path = ctx.save_shot("cy_left")
        ctx.log(f"  ✅ 已退出创意庭院并回到主界面（进入时截图：{entered_shot}）")
        ctx.log(f"     退出后截图：{path}")
        return True
