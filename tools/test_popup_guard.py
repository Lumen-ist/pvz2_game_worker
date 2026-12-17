"""弹窗守卫回归测试：只读图片/内存假上下文，不碰模拟器。

用法：
    python tools/test_popup_guard.py
"""

from __future__ import annotations

import os
import sys
import time
import json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from pvz2.popups import CloseControl, dismiss, find_close_controls  # noqa: E402
from pvz2.states import classify                                  # noqa: E402
from pvz2.vision import Matcher, load_rgb, rgb_to_gray           # noqa: E402


# (相对 refs/ 的路径, 期望点击点, 允许误差 px)
POSITIVES = [
    ("popup_regression/01_notice_20261216.png",       (1642, 91),  3),  # 今日公告
    ("popup_regression/02_newbie_20261216.png",       (1611, 143), 3),  # 今日新手狂欢季
    ("popup_regression/06_adcard_user_1714x1041.png", (1596, 92),  4),  # 用户附件：免广告卡
    ("r5c.png",                                       (1613, 73),  3),  # 1920 原始免广告卡
    ("r3.png",                                        (1641, 91),  3),  # 历史公告
    ("cy_panel.png",                                  (1632, 125), 3),  # 创意庭院（不同位置）
    ("friend_panel.png",                              (1568, 145), 3),  # 好友（不同位置/大小）
    ("adv_panel.png",                                 (1596, 134), 3),  # 植物探险
    ("day2.png",                                      (1584, 165), 3),  # 另一天的大弹窗
    ("mv_c.png",                                      (1594, 83),  3),
    ("after_go.png",                                  (1596, 200), 3),  # 更靠下的同款叉号
]

NEGATIVES = [
    "popup_regression/03_home_clean_20261216.png",
    "popup_regression/04_title_clean_20261216.png",
    "popup_regression/05_login_20261216.png",
    "r7_final.png",
    "shot_main2.png",
    "r2.png",
    "shot_launch2.png",
    "arena_panel.png",
    "daily_panel.png",
]

STATES = [
    ("popup_regression/01_notice_20261216.png",       "popup_generic"),
    ("popup_regression/02_newbie_20261216.png",       "popup_generic"),
    ("popup_regression/06_adcard_user_1714x1041.png", "popup_adcard"),
    ("popup_regression/03_home_clean_20261216.png",   "home"),
    ("popup_regression/04_title_clean_20261216.png",  "title"),
    ("popup_regression/05_login_20261216.png",        "login"),
    ("arena_panel.png",                               "panel"),
]


class FakeContext:
    """只用于验证 dismiss 的点击顺序，不连接 ADB。"""

    def __init__(self, adcard: bool):
        self.adcard = adcard
        self.actions: list[tuple] = []
        self.logs: list[str] = []
        self.dry_run = False
        self.timing = {"action_wait": 0}
        self._control = CloseControl(
            x=1642, y=91, x0=1609, y0=68, x1=1674, y1=115,
            width=66, height=48, score=0.97,
        )
        self.log = self.logs.append

    def close_controls(self):
        return [self._control]

    def find_ok(self, name):
        return self.adcard and name == "adcard_title"

    def find(self, name):
        # 免广告卡初始未勾选
        return {"chk_on": 0.50, "chk_off": 0.98}.get(name, 0.0), None

    def tap_key(self, key, why):
        self.actions.append(("tap_key", key))
        return True

    def tap_xy(self, x, y, why, check_guard=True):
        self.actions.append(("tap_xy", x, y))
        return True

    def frame(self, force=False):
        return None

    def rgb(self):
        return None

    def save_shot(self, tag):
        self.actions.append(("save_shot", tag))
        return f"<fake>/{tag}.png"


def main() -> int:
    failed = 0
    print("== 金色关闭控件：应命中的弹窗 ==")
    for rel, want, tol in POSITIVES:
        path = os.path.join(ROOT, "refs", rel)
        rgb = load_rgb(path)
        t0 = time.perf_counter()
        controls = find_close_controls(rgb)
        ms = (time.perf_counter() - t0) * 1000
        got = (controls[0].x, controls[0].y) if controls else None
        ok = (
            len(controls) == 1
            and got is not None
            and abs(got[0] - want[0]) <= tol
            and abs(got[1] - want[1]) <= tol
            and controls[0].score >= 0.90
        )
        failed += not ok
        print(
            f"{'✅' if ok else '❌'} {rel:<50} 命中 {len(controls)}  "
            f"中心={got} 期望={want}  {ms:.0f}ms"
        )

    print("\n== 非弹窗：应零命中，防止误点 ==")
    for rel in NEGATIVES:
        controls = find_close_controls(load_rgb(os.path.join(ROOT, "refs", rel)))
        ok = not controls
        failed += not ok
        print(f"{'✅' if ok else '❌'} {rel:<50} 命中 {len(controls)}")

    print("\n== 状态分类：通用检测器与旧模板分支 ==")
    with open(os.path.join(ROOT, "config.json"), encoding="utf-8-sig") as f:
        cfg = json.load(f)
    matcher = Matcher(os.path.join(ROOT, "assets", "templates"), cfg["templates"])
    for rel, want in STATES:
        rgb = load_rgb(os.path.join(ROOT, "refs", rel))
        got, _ = classify(matcher, rgb_to_gray(rgb), 0.75, rgb=rgb)
        ok = got == want
        failed += not ok
        print(f"{'✅' if ok else '❌'} {rel:<50} {got:<14} 期望={want}")
    # 无 rgb 时旧接口仍可离线使用
    rgb = load_rgb(os.path.join(ROOT, "refs", "r3.png"))
    got, _ = classify(matcher, rgb_to_gray(rgb), 0.75)
    ok = got == "popup_generic"
    failed += not ok
    print(f"{'✅' if ok else '❌'} 旧接口 classify(matcher, gray, threshold) 仍可用")

    print("\n== dismiss：点击顺序与留证 ==")
    fake = FakeContext(adcard=True)
    ok = dismiss(fake, "测试") is True
    want = [("tap_key", "adcard_checkbox"), ("save_shot", "popup_adcard_before_close"),
            ("tap_xy", 1642, 91)]
    good = ok and fake.actions == want
    failed += not good
    print(f"{'✅' if good else '❌'} 免广告卡：先勾选再点 X；actions={fake.actions}")
    fake = FakeContext(adcard=False)
    ok = dismiss(fake, "测试") is True
    want = [("save_shot", "popup_gold_x_before_close"), ("tap_xy", 1642, 91)]
    good = ok and fake.actions == want
    failed += not good
    print(f"{'✅' if good else '❌'} 普通弹窗：只点通用叉号；actions={fake.actions}")

    print(f"\n结果：{'全部通过' if failed == 0 else f'{failed} 项失败'}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
