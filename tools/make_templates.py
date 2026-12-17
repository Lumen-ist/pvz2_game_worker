"""从参考截图裁出模板图，并生成一张对照图供人工检查。

用法：python tools/make_templates.py
"""

from __future__ import annotations

import os

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REFS = os.path.join(ROOT, "refs")
TPL = os.path.join(ROOT, "assets", "templates")

# (模板名, 参考截图, 裁剪框 x0,y0,x1,y1)
SPECS = [
    ("login_btn",    "shot_launch2.png", (722, 878, 962, 928)),
    ("start_btn",    "r2.png",           (826, 834, 1104, 890)),
    ("popup_x",      "r3.png",           (1596, 60, 1658, 122)),
    ("adcard_title", "r5c.png",          (790, 42, 1108, 92)),
    ("home_signin",  "r7_final.png",     (255, 100, 350, 215)),
    ("chk_off",      "r5c.png",          (1656, 942, 1720, 1006)),
    ("chk_on",       "r6_check.png",     (1656, 942, 1720, 1006)),
    ("signin_anchor", "signin_panel.png", (1175, 905, 1395, 958)),
    ("friend_anchor", "friend_panel.png", (860, 108, 1040, 160)),
    ("friend_like_btn", "friend_panel.png", (1170, 978, 1450, 1038)),
    ("daily_anchor", "daily_panel.png", (895, 565, 1055, 690)),
    ("daily_friend", "daily_panel.png", (880, 740, 1045, 875)),
    ("adv_anchor", "adv_panel.png", (800, 38, 1110, 122)),
    ("adv_start", "adv_panel.png", (1350, 416, 1512, 468)),
    ("adv_stop", "adv_panel.png", (1394, 648, 1496, 702)),
    ("adv_done", "adv_w4.png", (860, 550, 1220, 680)),
    ("adv_finish_btn", "state_now.png", (845, 905, 1055, 970)),
    ("adv_locked", "adv_s1.png", (680, 330, 1300, 390)),
    ("adv_empty", "adv_s1.png", (820, 545, 1120, 600)),
    ("adv_auto", "verified.png", (320, 905, 560, 985)),
    ("adv_go", "verified.png", (770, 945, 1130, 1030)),
    ("adv_close_x", "adv_panel.png", (1580, 95, 1665, 180)),
    ("friend_close_x", "friend_panel.png", (1528, 96, 1610, 178)),
    # 竞技面板（点底部【竞技】弹出）：锚点用【超Z联赛】格子，入口用【创意庭院】标签
    ("arena_anchor", "arena_panel.png", (1000, 590, 1200, 700)),
    ("arena_courtyard", "arena_panel.png", (1085, 826, 1245, 895)),
    # 创意庭院首页（标题横幅「创作关卡」）
    ("cy_anchor", "cy_panel.png", (840, 70, 1255, 195)),
]


def main():
    os.makedirs(TPL, exist_ok=True)
    rows = []

    for name, ref, box in SPECS:
        src = os.path.join(REFS, ref)
        if not os.path.exists(src):
            print(f"[跳过] 缺少参考图 {src}")
            continue
        with Image.open(src) as im:
            crop = im.convert("RGB").crop(box)
        crop.save(os.path.join(TPL, f"{name}.png"))
        rows.append((name, ref, box, crop.copy()))
        print(f"[生成] {name}.png  {crop.size[0]}x{crop.size[1]}  源={ref} {box}")

    # 对照图：每行 = 标签 + 2x 放大的裁剪图
    label_w = 210
    pad = 10
    zoom = 2
    width = 1600
    heights = [max(c.size[1] * zoom, 44) + pad for _, _, _, c in rows]
    sheet = Image.new("RGB", (width, sum(heights) + pad), (30, 30, 30))
    draw = ImageDraw.Draw(sheet)
    y = pad
    for (name, ref, box, crop), h in zip(rows, heights):
        big = crop.resize((crop.size[0] * zoom, crop.size[1] * zoom), Image.NEAREST)
        sheet.paste(big, (label_w, y))
        draw.text((8, y + 6), name, fill=(255, 255, 0))
        draw.text((8, y + 24), f"{ref} {box}", fill=(180, 180, 180))
        draw.rectangle([label_w - 1, y - 1, label_w + big.size[0], y + big.size[1]],
                       outline=(0, 200, 0))
        y += h
    out = os.path.join(ROOT, "tools", "_contact.png")
    sheet.save(out)
    print(f"\n对照图: {out}")


if __name__ == "__main__":
    main()
