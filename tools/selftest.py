"""离线自测：把 refs/ 里的参考截图喂给分类器，检查每种状态是否识别正确。

用法：python tools/selftest.py
游戏更新后替换 refs/ 里的图再跑一遍，就知道模板有没有失效。
"""

from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from pvz2.states import classify                       # noqa: E402
from pvz2.vision import Matcher, load_rgb, rgb_to_gray  # noqa: E402

CASES = [
    ("shot_launch2.png", "login"),
    ("r2.png",           "title"),
    ("r3.png",           "popup_generic"),
    ("r5a.png",          "popup_generic"),
    ("r5c.png",          "popup_adcard"),
    ("r6_check.png",     "popup_adcard"),
    ("r7_final.png",     "home"),
    ("shot_main2.png",   "home"),
    ("arena_panel.png",  "panel"),
    # 创意庭院首页用的是和通用弹窗同一款橙色 ×，所以按既有分类法归为 popup
    ("cy_panel.png",     "popup_generic"),
    # 2026-12-16 本次从“官方登录”实机进入后采到的原始帧：
    # 公告(第一个) -> 新手狂欢季(第二个) -> 干净主界面；另有用户附件里的免广告卡。
    ("popup_regression/01_notice_20261216.png",       "popup_generic"),
    ("popup_regression/02_newbie_20261216.png",       "popup_generic"),
    ("popup_regression/03_home_clean_20261216.png",   "home"),
    ("popup_regression/04_title_clean_20261216.png",  "title"),
    ("popup_regression/05_login_20261216.png",        "login"),
    ("popup_regression/06_adcard_user_1714x1041.png", "popup_adcard"),
]


def main() -> int:
    with open(os.path.join(ROOT, "config.json"), encoding="utf-8-sig") as f:
        cfg = json.load(f)

    matcher = Matcher(os.path.join(ROOT, "assets", "templates"), cfg["templates"])
    threshold = cfg["thresholds"]["match"]
    passed = failed = skipped = 0

    print(f"{'参考图':<46}{'期望':<16}{'实际':<16}{'分数':>6}  结果")
    print("-" * 96)
    for name, expected in CASES:
        path = os.path.join(ROOT, "refs", name)
        if not os.path.exists(path):
            print(f"{name:<46}{expected:<16}{'-':<16}{'-':>6}  跳过(无文件)")
            skipped += 1
            continue
        gray = rgb_to_gray(load_rgb(path))
        rgb = load_rgb(path)
        state, score = classify(matcher, gray, threshold, rgb=rgb)
        ok = state == expected
        if ok:
            passed += 1
        else:
            failed += 1
        print(f"{name:<46}{expected:<16}{state:<16}{score:>6.2f}  {'✅' if ok else '❌'}")

    print("-" * 96)
    print(f"通过 {passed} / 失败 {failed} / 跳过 {skipped}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
