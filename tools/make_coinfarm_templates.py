"""从本次实机原始帧生成刷金币功能的稳定识别锚点。"""

from __future__ import annotations

import os

from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REF = os.path.join(ROOT, "refs", "coinfarm")
OUT = os.path.join(ROOT, "assets", "coinfarm")

SPECS = [
    ("map_node18.png", "31_map_current.png", (895, 530, 1040, 650)),
    ("galaxy_kungfu.png", "gal_slow_step7.png", (790, 235, 1140, 860)),
    ("deck_slot1_original_sunflower.png", "p2_chooser.png", (8, 115, 184, 226)),
    ("deck_slot2_imitater_sunflower.png", "p2_chooser.png", (8, 232, 184, 342)),
    ("deck_slot3_white_radish.png", "p2_chooser.png", (8, 352, 184, 456)),
    # 选植物滚动列表里的三张目标卡（脸部艺术区；原始/萝卜取自旧卡槽，变身取自实机列表）。
    ("seed_original_face.png", "p2_chooser.png", (34, 142, 152, 208)),
    ("seed_imitater_face.png", "48_seed_scroll_03.png", (432, 843, 532, 910)),
    ("seed_radish_face.png", "p2_chooser.png", (30, 376, 148, 445)),
    # 只取文字主体（避开左右卡槽）；清空重选后的新卡组下仍为0.996，
    # 而整条横幅会因底层卡牌不同从0.999掉到约0.93。
    ("ready_banner.png", "20_setup_ready.png", (250, 778, 1800, 846)),
    # 空卡组时右下开始按钮会变暗；用顶部标题锚点仍能稳定认出选植物界面。
    ("chooser_title.png", "43_cleared_stable.png", (480, 0, 920, 85)),
]


def main():
    os.makedirs(OUT, exist_ok=True)
    for name, src, box in SPECS:
        path = os.path.join(REF, src)
        with Image.open(path) as im:
            crop = im.convert("RGB").crop(box)
        crop.save(os.path.join(OUT, name))
        print(name, crop.size, box)


if __name__ == "__main__":
    main()
