"""验证：能不能把 9 个世界页签逐个点开。

判定方式：每次点完页签，取列表区域画面的指纹（灰度总和），
与上一个页签比较——不同即说明确实切过去了。
"""

from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from pvz2.context import Context            # noqa: E402
from pvz2.modules.adventure import Adventure  # noqa: E402

LIST_REGION = (600, 230, 1500, 960)


def fingerprint(ctx) -> int:
    ctx.frame(force=True)
    g = ctx.frame()
    x0, y0, x1, y1 = LIST_REGION
    return int(g[y0:y1, x0:x1].sum())


def main() -> int:
    with open(os.path.join(ROOT, "config.json"), encoding="utf-8-sig") as f:
        cfg = json.load(f)
    ctx = Context(cfg, log=print)
    ctx.ensure_device()

    mod = Adventure(ctx)
    if not mod._open_panel():
        print("❌ 打不开植物探险面板")
        return 1

    results = []
    prev = None

    def visit(slot, tab):
        nonlocal prev
        mod._select_tab(slot, tab)
        fp = fingerprint(ctx)
        changed = prev is None or fp != prev
        results.append((tab, changed))
        print(f"  页签{tab}: 指纹={fp}  {'切换成功' if changed else '⚠ 画面没变'}")
        prev = fp

    mod._tab_top()
    for i in range(4):
        visit(i, i + 1)

    mod._tab_bottom()
    for i in range(4):
        visit(i, 6 + i)

    mod._swipe(450, 337, 337 + 191, "回退一格")
    visit(0, 5)

    ok = sum(1 for _, c in results if c)
    print(f"\n结果：{ok}/{len(results)} 个页签切换成功")

    # 关闭并回主界面
    ctx.close_panel(0)
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
