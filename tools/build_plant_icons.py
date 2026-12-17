"""从实机原始截屏裁出当前40项已解锁植物的探险奖励图标。

数据来源：refs/adventure/captured_20261217/<tab>_<top|bottom>.png
图标位置不是盲猜固定坐标：先用 adv_start 模板找到紫色【开始】按钮的真实中心，
同一行的奖励碎片图标相对按钮中心的偏移固定为 (-519, -2)，裁 84×76。
2026-12-17 用户解锁全部位置：保留昨日其他页原始帧，重拍发生变化的
tab2/tab5/tab9（狂野西部第3项、天空之城第2/3项、月球基地两项）。

用法：python tools/build_plant_icons.py
"""

from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PIL import Image  # noqa: E402

from pvz2.vision import Matcher, load_rgb, rgb_to_gray  # noqa: E402

REFS = os.path.join(ROOT, "refs", "adventure", "captured_20261217")
OUT = os.path.join(ROOT, "assets", "plants")


def main():
    with open(os.path.join(ROOT, "data", "adventure_catalog.json"), encoding="utf-8") as f:
        catalog = json.load(f)
    with open(os.path.join(ROOT, "config.json"), encoding="utf-8-sig") as f:
        cfg = json.load(f)
    matcher = Matcher(os.path.join(ROOT, "assets", "templates"), cfg["templates"])
    os.makedirs(OUT, exist_ok=True)
    made = []
    for tab in range(1, 10):
        items = [x for x in catalog["items"] if x["tab"] == tab]
        for page, subset in (("top", items[:3]), ("bottom", items[-3:])):
            if page == "bottom" and len(items) <= 3:
                continue
            path = os.path.join(REFS, f"{tab:02d}_{page}.png")
            rgb = load_rgb(path)
            hits = matcher.find_all(rgb_to_gray(rgb), "adv_start", 0.75)
            hits.sort(key=lambda h: h[1][1])
            available = [i for i, item in enumerate(subset)
                         if (item.get("current_observation") or item["initial"])["status"] == "available"]
            # bottom 页会包含与 top 重叠的前三个位置之一；只处理逻辑序号 >=3 的条目。
            if page == "bottom":
                # hits 属于本页所有 available 行，按页内位置建立映射后再取 wanted。
                mapping = dict(zip(available, hits))
                wanted_hits = [
                    (i, mapping[i])
                    for i, item in enumerate(subset)
                    if items.index(item) >= 3 and i in mapping
                ]
            else:
                wanted_hits = list(zip(available, hits))
            for i, (score, (hx, hy)) in wanted_hits:
                item = subset[i]
                cx, cy = int(round(hx)) - 519, int(round(hy)) - 2
                box = (cx - 42, cy - 38, cx + 42, cy + 38)
                im = Image.open(path).convert("RGBA").crop(box)
                target = os.path.join(ROOT, item["icon"])
                im.save(target)
                made.append((item["id"], item["title"], score, box))
                print(f"{item['id']} {item['title']} start={score:.2f} box={box}")
    print(f"生成 {len(made)} 张，期望 40；目录 {OUT}")
    if len(made) != 40:
        raise SystemExit("图标数量与名录不符：请检查 adv_start 命中")


if __name__ == "__main__":
    main()
