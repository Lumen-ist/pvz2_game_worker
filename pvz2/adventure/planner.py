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


def validate_template_steps(steps: list[dict], catalog: dict) -> tuple[list[dict], str | None]:
    """每日模板只校验静态合法性，不绑定今天的剩余次数。

    同一种植物可在模板里配置多次；实际当天能用几次由套用时按最新实屏余量裁剪。
    """
    by = {x["id"]: x for x in catalog["items"]}
    if not isinstance(steps, list) or not steps:
        return [], "模板至少需要一个植物步骤"
    if len(steps) > 200:
        return [], "单个模板最多200个步骤"
    out, counts = [], {}
    for raw in steps:
        if not isinstance(raw, dict) or raw.get("item_id") not in by:
            return [], f"未知植物步骤 {raw.get('item_id') if isinstance(raw, dict) else raw!r}"
        iid = raw["item_id"]
        try:
            priority = int(raw.get("priority", 2))
        except (TypeError, ValueError):
            return [], f"{iid}: priority 必须是整数"
        if not 0 <= priority <= 9:
            return [], f"{iid}: priority 必须在 0–9（越小越优先）"
        counts[iid] = counts.get(iid, 0) + 1
        if counts[iid] > 30:
            return [], f"{by[iid].get('name') or iid}: 单模板最多30次"
        out.append({"item_id": iid, "priority": priority, "is_fallback": bool(raw.get("is_fallback", False)),
                    "name": by[iid].get("name"), "duration_seconds": by[iid].get("duration_seconds")})
    return out, None


def fit_template_to_current_state(steps: list[dict], catalog: dict, states: dict[str, dict],
                                  active_runs: list[dict] | None = None) -> tuple[list[dict], list[dict]]:
    """把模板按今日余量装进草稿：顺序/优先级/补位不变，配额不足的副本跳过并报告。

    使用与手工保存完全相同的 validate_plan_steps 规则（未知次数/同植物占用/耗尽都不猜），
    因而不会生成一个保存时会被拒绝的计划。返回(可套用步骤, 被削减说明)。
    """
    active_runs = active_runs or []
    chosen: list[dict] = []
    report: dict[str, dict] = {}
    for raw in steps:
        iid = raw.get("item_id")
        item = next((x for x in catalog["items"] if x["id"] == iid), None)
        if item is None:
            continue
        info = report.setdefault(iid, {"item_id": iid, "name": item.get("name") or iid,
                                      "requested": 0, "applied": 0, "reason": ""})
        info["requested"] += 1
        candidate = {"item_id": iid, "priority": raw.get("priority", 2), "is_fallback": bool(raw.get("is_fallback", False))}
        accepted, err = validate_plan_steps(chosen + [candidate], catalog, states, active_runs)
        if err is None:
            chosen = accepted
            info["applied"] += 1
        else:
            info["reason"] = err
    adjustments = []
    for raw in steps:
        iid = raw.get("item_id")
        info = report.get(iid)
        if info and info["requested"] > info["applied"] and info not in adjustments:
            info["available"] = info["applied"]
            adjustments.append(info)
    return chosen, adjustments
