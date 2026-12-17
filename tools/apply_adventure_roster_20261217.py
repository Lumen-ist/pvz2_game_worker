"""应用用户 2026-12-17 确认的植物实名，以及新解锁位置的实机观测。

只更新名录（名称、已解锁关卡/时长/图标、当前观测），不改写历史 initial 基线。
--write-db 时另外把本次新读出的4项剩余次数写入本地 SQLite。
"""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

NAMES = {
    1: "豌豆射手", 2: "卷心菜投手", 3: "向日葵",
    4: "玉米投手", 5: "地刺", 6: "弹簧豆",
    7: "双向豌豆射手", 8: "巴豆", 9: "闪电芦苇",
    10: "火葫芦", 11: "白萝卜",
    12: "土豆地雷", 13: "坚果", 14: "冰冻生菜",
    15: "大喷菇", 16: "磁力菇",
    17: "缠绕水草", 18: "鳄梨",
    19: "火焰豌豆射手",
    20: "旋转芜菁", 21: "旋涡枇杷", 22: "电离红掌",
    23: "红针花", 24: "波罗蜜",
    25: "潜伏芹菜", 26: "复活萝卜",
    27: "原始豌豆射手", 28: "香水蘑菇",
    29: "毒影菇", 30: "月光花",
    31: "番莲工程师", 32: "莲藕射手",
    33: "冬瓜守卫", 34: "芦荟医师",
    35: "石斛防风网", 36: "千金藤",
    37: "海蘑菇", 38: "噗噗鱼藤",
    # 用户说明月球基地是重力树和宇宙豌豆射手；现图标中苹果树为重力树。
    # 旧记录里唯一“探险次数耗尽”的第39项（现恢复为月球基地-第3天，剩余2次）对应宇宙豌豆。
    39: "宇宙豌豆射手", 40: "重力树",
}

# 本次全量扫描后新可读的卡片：来源 refs/adventure/captured_20261217。
NEW_OBS = {
    "adv-009": {"world_id": "wild_west", "stage": "第10天", "duration": "08:00:00", "duration_seconds": 28800, "attempts": 2},
    "adv-021": {"world_id": "sky_city", "stage": "第7天", "duration": "02:00:00", "duration_seconds": 7200, "attempts": 5},
    "adv-022": {"world_id": "sky_city", "stage": "第9天", "duration": "04:00:00", "duration_seconds": 14400, "attempts": 3},
    "adv-039": {"world_id": "moon", "stage": "第3天", "duration": "08:00:00", "duration_seconds": 28800, "attempts": 2},
    # 修正世界归属：月球基地有且只有这两项；原第39项不是海底第三项。
    "adv-040": {"world_id": "moon", "stage": "第8天", "duration": "02:00:00", "duration_seconds": 7200, "attempts": 5},
}

OBSERVED_AT = "2026-12-17T11:48:23+08:00"


def main():
    path = os.path.join(ROOT, "data", "adventure_catalog.json")
    with open(path, encoding="utf-8") as f:
        catalog = json.load(f)
    world_by_id = {w["id"]: w for w in catalog["worlds"]}
    for item in catalog["items"]:
        ordinal = item["ordinal"]
        item["name"] = NAMES[ordinal]
        item["name_source"] = "用户确认 2026-12-17"
        item["name_confirmed_at"] = "2026-12-17"
        if item["id"] in NEW_OBS:
            obs = NEW_OBS[item["id"]]
            for key, value in obs.items():
                if key != "attempts":
                    item[key] = value
            item["icon"] = f"assets/plants/{item['id']}.png"
            item["unlocked_observed_at"] = OBSERVED_AT
            item.pop("requirement", None)
            item.pop("note", None)
        # 月球基地对应第9页签的两项；slot 是世界内顺序，不是页签全局序号。
        if item["world_id"] == "moon":
            item["tab"] = 9
            item["world_slot"] = 1 if item["id"] == "adv-039" else 2
        world_name = world_by_id[item["world_id"]]["name"]
        item["title"] = f"{world_name}-{item['stage']}"
        item["current_observation"] = {
            "at": OBSERVED_AT, "status": "available", "remaining_attempts": NEW_OBS.get(item["id"], {}).get("attempts"),
        }
    # 旧项目的当前次数由本地状态迁移脚本回填（保留已经发生过的领取/开始变化）。
    current_path = os.path.join(ROOT, "data", ".adventure_current_attempts.json")
    if os.path.isfile(current_path):
        with open(current_path, encoding="utf-8") as f:
            attempts = json.load(f)
        for item in catalog["items"]:
            if item["id"] not in NEW_OBS and item["id"] in attempts:
                item["current_observation"]["remaining_attempts"] = attempts[item["id"]]
    catalog["schema_version"] = 3
    catalog["roster_updated_at"] = "2026-12-17"
    catalog["name_policy"] = "植物实名由用户在 2026-12-17 确认；40项均已解锁并实机盘点。initial保留2026-12-16历史基线，current_observation为最新观测。"
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(catalog, f, ensure_ascii=False, indent=2)
        f.write("\n")
    if "--write-db" in sys.argv:
        from pvz2.framework.store import Store
        store = Store(os.path.join(ROOT, "data", "pvz2.db"))
        observations = [{"item_id": item_id, "status": "available", "remaining_attempts": data["attempts"],
                         "slot": None, "confidence": 1.0, "evidence": {"source": "research_adventure_tab*_visible", "observed_at": OBSERVED_AT}}
                        for item_id, data in NEW_OBS.items()]
        result = store.apply_adventure_scan(observations, source="roster_vision_verified", observed_at=OBSERVED_AT)
        print("DB changed", result["changed"])
    print("names", len(NAMES), "icons", sum(bool(x.get("icon")) for x in catalog["items"]))


if __name__ == "__main__":
    main()
