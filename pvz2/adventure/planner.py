"""植物探险计划：纯调度策略，不接触ADB/UI，便于用模拟时钟验证。"""
from __future__ import annotations

from datetime import datetime, timedelta


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        return dt if dt.tzinfo else dt.astimezone()
    except (TypeError, ValueError):
        return None


def due_time(started_at: str, duration_seconds: int) -> str:
    return (parse_time(started_at) + timedelta(seconds=int(duration_seconds))).isoformat(timespec="seconds")


def recommend_order(steps: list[dict], catalog: dict) -> list[dict]:
    """推荐默认顺序：玩家优先级高→低；同优先级长耗时8h→4h→2h先派，减少长杆拖到次日。

    仅返回排序结果，不修改输入。相同植物后续副本仍保留，运行期由硬互斥锁跳过。
    """
    by = {x["id"]: x for x in catalog["items"]}
    def key(pair):
        i, s = pair
        item = by.get(s.get("item_id"), {})
        return (int(s.get("priority", 2)), -int(item.get("duration_seconds") or 0),
                int(item.get("ordinal") or 999), i)
    return [s for _, s in sorted(enumerate(steps), key=key)]


def choose_dispatch(steps: list[dict], blocked_items: set[str], idle_slots: int,
                    available: dict[str, int | None], *, allow_fallback: bool = True) -> list[dict]:
    """按当前顺序逐槽动态选择；同植物硬互斥；剩余次数不足/未知不派；补位只在主请求无可派时用。

    steps为尚未出发的planned步骤，按UI顺序排列；available[id]为当前剩余次数，None表示未知→不派。
    返回被选中步骤列表（对象原样），不修改输入；调用方派发成功后须将其植物加入blocked_items。
    """
    blocked = set(blocked_items)
    remaining = {k: (None if v is None else max(0, int(v))) for k, v in available.items()}
    chosen: list[dict] = []
    while len(chosen) < max(0, int(idle_slots)):
        pick = None
        for fallback_pass in (False, True):
            if fallback_pass and not allow_fallback:
                break
            for step in steps:
                if step in chosen or bool(step.get("is_fallback")) != fallback_pass:
                    continue
                item_id = step.get("item_id")
                if item_id in blocked:
                    continue
                left = remaining.get(item_id)
                if left is None or left <= 0:
                    continue
                pick = step
                break
            if pick is not None:
                break
        if pick is None:
            break
        item_id = pick["item_id"]
        chosen.append(pick)
        blocked.add(item_id)
        if remaining.get(item_id) is not None:
            remaining[item_id] -= 1
    return chosen


def validate_plan_steps(steps: list[dict], catalog: dict, states: dict[str, dict],
                        active_runs: list[dict], *, fallback_allowed_by_entry: bool = True) -> tuple[list[dict], str | None]:
    """校验并标准化用户提交的待命步骤。已有运行/待领取会占用同植物剩余次数。"""
    by = {x["id"]: x for x in catalog["items"]}
    if not isinstance(steps, list):
        return [], "steps 必须是列表"
    active_counts: dict[str, int] = {}
    linked = set()
    for r in active_runs:
        # 防御性一致化：最新实屏已说available/exhausted时，旧run即使还没对账也绝不能
        # 再扣同一株的次数（用户手工领取后曾出现余1次却校验成最多0次）。
        if (states.get(r.get("item_id")) or {}).get("status") not in ("exploring", "completed"):
            continue
        active_counts[r["item_id"]] = active_counts.get(r["item_id"], 0) + 1
        linked.add(r["item_id"])
    # 画面里正在探险/待领取、但尚未进入本计划runs账本的（手工/旧记录）同样占用一次次数，
    # 不能因为没被接管就把它当成可同时再派。
    for iid, st in states.items():
        if iid not in linked and st.get("status") in ("exploring", "completed"):
            active_counts[iid] = active_counts.get(iid, 0) + 1
    out = []
    counts: dict[str, int] = {}
    for raw in steps:
        if not isinstance(raw, dict):
            return [], "每个步骤必须是对象"
        item_id = raw.get("item_id")
        if item_id not in by:
            return [], f"未知植物步骤 {item_id!r}"
        try:
            priority = int(raw.get("priority", 2))
        except (TypeError, ValueError):
            return [], f"{item_id}: priority 必须是整数"
        if not 0 <= priority <= 9:
            return [], f"{item_id}: priority 必须在 0–9（越小越优先）"
        fallback = bool(raw.get("is_fallback", False))
        if fallback and not fallback_allowed_by_entry:
            return [], f"{item_id}: 当前不允许补位步骤"
        counts[item_id] = counts.get(item_id, 0) + 1
        left = states.get(item_id, {}).get("remaining_attempts")
        usable = None if left is None else max(0, int(left) - active_counts.get(item_id, 0))
        if usable is None:
            return [], f"{item_id}: 剩余次数未知，请先同步探险状态再排入"
        if counts[item_id] > usable:
            return [], f"{item_id}: 最多还能安排 {usable} 次（剩余次数已扣除进行中/待领取）"
        out.append({"item_id": item_id, "priority": priority, "is_fallback": fallback,
                    "name": by[item_id].get("name"), "duration_seconds": by[item_id].get("duration_seconds")})
    return out, None
