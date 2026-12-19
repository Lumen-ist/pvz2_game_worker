"""植物探险奖励：按本地时间账本预测→快路径定位→直接领取（不看广告）。

实机结论（1920×1080）：
    1. 列表的“探险完成”金橙横幅（adv_done）可点击，打开独立完成面板；
    2. 面板底部只有一枚紫色【完成探险】按钮，点击后直接返回列表；
       “观看广告·翻倍领取”是另一组黄/绿图标，本模块绝不点击；
    3. 领取后该行变成紫色【开始】/available，空闲小队加1；剩余次数以领取后
       该行实际显示的数字为准（不再假设一定比本地旧值少1，跨日可能已恢复次数）。
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import cv2
import numpy as np

from ..errors import StepError
from .vision import parse_page

CN_TZ = timezone(timedelta(hours=8))


class ClaimError(StepError):
    pass


def _parse_time(value):
    if not value:
        return None
    try:
        d = datetime.fromisoformat(str(value))
        if d.tzinfo is None:
            d = d.replace(tzinfo=CN_TZ)
        return d
    except Exception:
        return None


def build_claim_plan(states: dict, catalog: dict, tasks: list[dict], now: datetime | None = None) -> dict:
    """纯计算：根据最近系统探险任务与本地计时预测到期奖励。

    对每个 exploring：
      - 优先用 details.started_estimate.at（点击开始后立即记的精确估计），
        或历史 succeeded explore 任务结果 started 列表的 finished_at（保守略晚）；
      - ready_at = start_at + catalog.duration_seconds；
      - 有系统来源且 now >= ready_at → 高度可能已完成，可走快速定位；
      - 若某个 exploring 没有系统启动凭证，则不能信本地计时 → 标记 fallback_required，
        让任务回退到全量只读扫描，以屏幕为准。
    """
    now = now or datetime.now(CN_TZ)
    if now.tzinfo is None:
        now = now.replace(tzinfo=CN_TZ)
    by_id = {x["id"]: x for x in catalog["items"]}
    system_starts: dict[str, dict] = {}
    for t in sorted(tasks, key=lambda x: x.get("created_at") or ""):
        if t.get("feature") != "adventure" or t.get("action") != "explore" or t.get("status") != "succeeded":
            continue
        result = t.get("result") or {}
        if not isinstance(result, dict):
            continue
        for item_id in result.get("started") or []:
            system_starts[item_id] = {
                "task_id": t.get("id"), "at": t.get("finished_at") or t.get("started_at") or t.get("created_at"),
            }
    rows, fallback_reasons = [], []
    for item_id, st in states.items():
        item = by_id.get(item_id)
        status = st.get("status")
        if item is None or status not in ("exploring", "completed"):
            continue
        details = st.get("details") or {}
        title = item.get("title") or f"{item_id}（未确认名称）"
        duration = item.get("duration_seconds")
        started_est = details.get("started_estimate") or {}
        start_raw = started_est.get("at") if isinstance(started_est, dict) else None
        # started_estimate 只由本系统 mark_exploration_started 写入，本身即是系统来源凭证。
        origin = "system" if start_raw else "external_or_unknown"
        provenance = "started_estimate" if origin == "system" else None
        if origin != "system" and item_id in system_starts:
            start_raw = system_starts[item_id]["at"]
            origin = "system"
            provenance = "explore_task_result"
        row = {
            "item_id": item_id, "title": title, "tab": item["tab"], "world_slot": item["world_slot"],
            "duration_seconds": duration, "duration": item.get("duration"),
            "status": status, "origin": origin, "provenance": provenance,
            "start_at": start_raw, "last_seen_exploring": st.get("observed_at"),
        }
        if status == "completed":
            row.update({"prediction": "completed_on_screen", "predicted_due": True, "needs_scan": False,
                        "seconds_remaining": 0})
        elif duration is None:
            row.update({"prediction": "duration_unknown", "predicted_due": False, "needs_scan": True,
                        "seconds_remaining": None})
            fallback_reasons.append(f"{item_id} 缺少时长，无法按时间预测")
        elif origin == "system":
            start_dt = _parse_time(start_raw)
            if start_dt is None:
                row.update({"prediction": "start_time_unreadable", "predicted_due": False, "needs_scan": True,
                            "seconds_remaining": None})
                fallback_reasons.append(f"{item_id} 的本地启动时间无法解析")
            else:
                ready = start_dt + timedelta(seconds=int(duration))
                remain = max(0, (ready - now).total_seconds())
                due = now >= ready
                row.update({"expected_ready_at": ready.isoformat(timespec="seconds"),
                            "seconds_remaining": int(remain), "predicted_due": due, "needs_scan": False,
                            "prediction": "timer_due" if due else "timer_waiting"})
        else:
            # 没有系统启动凭证：即便最后见到 exploring 的时间+时长已过，也只能建议扫描，不能直接断定。
            seen = _parse_time(st.get("observed_at")) or now
            latest_due = seen + timedelta(seconds=int(duration))
            row.update({"expected_ready_at": None, "latest_possible_ready_at": latest_due.isoformat(timespec="seconds"),
                        "predicted_due": False, "needs_scan": True,
                        "prediction": "unknown_origin_possibly_due" if now >= latest_due else "unknown_origin_early",
                        "seconds_remaining": None})
            fallback_reasons.append(f"{item_id} 没有本系统启动凭证，计时不可信")
        rows.append(row)
    rows.sort(key=lambda r: (r["item_id"]))
    candidates = [
        r for r in rows
        if r["status"] == "completed" or (r["status"] == "exploring" and r["origin"] == "system" and r["predicted_due"])
    ]
    upcoming = sorted(
        [r for r in rows if r["status"] == "exploring" and r["origin"] == "system" and not r["predicted_due"]],
        key=lambda r: r.get("seconds_remaining") or 1e12,
    )
    return {
        "generated_at": now.isoformat(timespec="seconds"),
        "items": rows, "due_candidates": candidates, "upcoming": upcoming,
        "due_count": len(candidates), "fallback_required": bool(fallback_reasons),
        "fallback_reasons": fallback_reasons,
        "method": "history_time_prediction",
    }


def claim_button(rgb: np.ndarray) -> dict | None:
    """只检测完成面板的紫色【完成探险】按钮，不点绿色意外发现或广告翻倍。

    普通面板：按钮约(954,916)。2026-12-19红针花领取时出现“意外发现”
    额外绿色按钮，紫色完成按钮右移且上移为约(1163,853)，旧ROI [740..1180]
    又窄又低会漏检并把成功留在模态框报错。扩大到底部可容纳两种布局的净区；
    紫色填充+宽高/面积约束仍只命中完成按钮，绿色意外发现不满足颜色条件。
    """
    x0, y0, x1, y1 = (700, 780, 1360, 990)
    reg = rgb[y0:y1, x0:x1].astype(np.int16)
    r, g, b = reg[..., 0], reg[..., 1], reg[..., 2]
    mask = ((b > 120) & ((b - g) > 45) & ((r - g) > 15) & (r > 70)).astype(np.uint8)
    n, labels, stats, cents = cv2.connectedComponentsWithStats(mask, 8)
    choices = []
    for i in range(1, n):
        x, y, w, h, area = [int(v) for v in stats[i]]
        if 140 <= w <= 280 and 36 <= h <= 90 and area >= 3000:
            cx, cy = float(cents[i][0]) + x0, float(cents[i][1]) + y0
            choices.append({"x": round(cx, 1), "y": round(cy, 1), "width": w, "height": h,
                            "area": area, "bbox": [x + x0, y + y0, w, h]})
    if not choices:
        return None
    return max(choices, key=lambda v: v["area"])


def _item_location(catalog: dict, item_id: str) -> dict:
    items = sorted(catalog["items"], key=lambda x: x["ordinal"])
    target = next(x for x in items if x["id"] == item_id)
    siblings = sorted([x for x in items if x["tab"] == target["tab"]], key=lambda x: x["ordinal"])
    pos = siblings.index(target)
    n = len(siblings)
    use_bottom = pos >= 3
    slot = pos - (n - 3) if use_bottom else pos
    return {"item": target, "pos": pos, "count": n, "use_bottom": use_bottom, "slot": slot}


def claim_completed_item(ctx, ui, catalog: dict, item_id: str, rt=None) -> dict:
    """仅对已用预测定位且屏幕识别为 completed 的行：点横幅→紫色完成→回列表复核。"""
    loc = _item_location(catalog, item_id)
    title = loc["item"].get("title") or item_id
    ui.select_tab(loc["item"]["tab"])
    if loc["use_bottom"]:
        ui.list_bottom()
    else:
        ui.list_top()
    rgb = ui.frame()
    page = parse_page(rgb, ctx.matcher, ctx.threshold)
    row = page.rows[loc["slot"]]
    if row.status in ("available", "exhausted"):
        # 预测到期但屏幕实际已可开始：可能用户已经在外部领取。不点击，交给上层对账。
        # 最后一次探险领完后不是紫色开始，而是“探险次数耗尽”，同样是已领取终态。
        return {"item_id": item_id, "title": title,
                "outcome": "already_available" if row.status == "available" else "already_exhausted",
                "clicked": False, "observed_status": row.status,
                "observed_remaining_attempts": 0 if row.status == "exhausted" else row.remaining_attempts}
    if row.status == "exploring":
        # 计时边界或服务器时间略慢时可能还差一两秒：不视为故障，更不点击，只报告仍需等待。
        return {"item_id": item_id, "title": title, "outcome": "not_ready_yet", "clicked": False,
                "observed_status": row.status, "observed_remaining_attempts": row.remaining_attempts}
    if row.status != "completed":
        shot = ctx.save_shot(f"adv_claim_expected_completed_{item_id}")
        raise ClaimError(
            f"{item_id} {title} 预测可能可领，但实屏定位行状态为 {row.status}，不是 completed；"
            f"为安全不点击。现场：{shot}"
        )
    evidence_banner = ctx.save_shot(f"adv_claim_{item_id}_completed_banner")
    ev = row.evidence or {}
    bx, by = float(ev["x"]), float(ev["y"])
    if rt is not None:
        rt.log(f"定位 {item_id} {title}：页签{loc['item']['tab']} {'底屏' if loc['use_bottom'] else '顶屏'}槽{loc['slot']} → 识别【探险完成】({bx:.0f},{by:.0f})")
    if not ui.tap(bx, by, f"打开 {title} 的探险完成奖励面板"):
        raise ClaimError(f"{item_id} 完成横幅点击未发出")
    btn = None
    deadline = time.monotonic() + 4.5
    while time.monotonic() < deadline:
        time.sleep(0.3)
        rgb = ui.frame()
        btn = claim_button(rgb)
        if btn:
            break
    if not btn:
        shot = ctx.save_shot(f"adv_claim_{item_id}_modal_not_detected")
        raise ClaimError(f"{item_id} 点击完成后未检测到紫色【完成探险】奖励面板；不盲点。现场：{shot}")
    evidence_modal = ctx.save_shot(f"adv_claim_{item_id}_modal")
    if rt is not None:
        rt.log(
            f"已打开奖励面板，识别紫色【完成探险】@({btn['x']:.0f},{btn['y']:.0f})，"
            "直接领取；不点广告翻倍",
            data={"item_id": item_id, "button": btn, "evidence": evidence_modal},
            level="info",
        )
    # 这里已先用claim_button的紫色填充/形状/面积规则验证是当前奖励面板的
    # 【完成探险】。新“意外发现”布局把紫色按钮移到约(1163,853)，落在旧安全
    # 黑名单的“疑似立即完成”矩形内且旧unless模板不匹配；此调用只豁免这个
    # 已严格识别的按钮，不放开其它任何坐标或绿色【意外发现】/广告控件。
    if not ui.tap(btn["x"], btn["y"], f"直接点【完成探险】领取 {title}（不看广告）", check_guard=False):
        raise ClaimError(f"{item_id} 紫色完成探险点击未发出")
    # 领取成功实机约1秒回列表；轮询确认按钮消失，再重新定位该行看到紫色开始按钮。
    deadline = time.monotonic() + 9.0
    observed_after = None
    observed_remaining = None
    while time.monotonic() < deadline:
        time.sleep(0.35)
        rgb = ui.frame()
        if claim_button(rgb) is not None:
            continue
        observed_row = parse_page(rgb, ctx.matcher, ctx.threshold).rows[loc["slot"]]
        observed_after = observed_row.status
        observed_remaining = getattr(observed_row, "remaining_attempts", None)
        # 领奖后的合法终态：还有次数→紫色【开始】available；最后一次领取后次数归零→
        # “探险次数耗尽”exhausted。旧实现只认available，会把成功领取误报失败并中断
        # 后面的到期项，导致“只领了闪电芦苇，其余和续排都没跟上”。
        if observed_after in ("available", "exhausted"):
            if observed_after == "exhausted":
                observed_remaining = 0
            break
    # 领取成功后列表可能先恢复紫色按钮、数字描边还在最后一帧动画；短轮询把实屏次数读稳。
    # 读不清时返回None，上层回退本地扣减并将在下次全量扫描被真实值纠正。
    if observed_after == "available" and observed_remaining is None:
        ocr_deadline = time.monotonic() + 1.5
        while time.monotonic() < ocr_deadline:
            time.sleep(0.2)
            rgb = ui.frame()
            probe = parse_page(rgb, ctx.matcher, ctx.threshold).rows[loc["slot"]]
            probe_remaining = getattr(probe, "remaining_attempts", None)
            if probe.status == "available" and probe_remaining is not None:
                observed_remaining = probe_remaining
                break
            if probe.status == "exhausted":
                observed_after = "exhausted"
                observed_remaining = 0
                break
    if observed_after not in ("available", "exhausted"):
        shot = ctx.save_shot(f"adv_claim_{item_id}_not_verified")
        raise ClaimError(
            f"{item_id} 已点完成探险，但 {9}s 内未确认列表目标行回到 available/exhausted 终态（最后读到{observed_after}）；现场：{shot}"
        )
    evidence_after = ctx.save_shot(f"adv_claim_{item_id}_received")
    if rt is not None:
        rt.log(
            f"✅ {item_id} {title} 直接领取成功：奖励面板→【完成探险】→列表确认终态 {observed_after}；未观看广告",
            level="success", data={"item_id": item_id, "button": btn, "evidence": evidence_after},
        )
    return {
        "item_id": item_id, "title": title, "outcome": "claimed", "clicked": True,
        "clicked_banner": [bx, by], "clicked_complete": [btn["x"], btn["y"]],
        "button": btn, "status_after": observed_after, "ad_watched": False,
        "observed_remaining_attempts": observed_remaining,
        "evidence_banner": evidence_banner, "evidence_modal": evidence_modal, "evidence_after": evidence_after,
    }
