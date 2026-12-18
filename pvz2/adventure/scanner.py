"""全量扫描植物探险：9 个页签 × (顶部页 + 底部页) → 40 条实时状态。"""

from __future__ import annotations

from dataclasses import dataclass, field

from .navigator import AdventureUI
from .vision import PageObservation, merge_pages, parse_page

STATUS_LABEL = {
    "available": "可开始",
    "exploring": "探险中",
    "completed": "已完成待领取",
    "exhausted": "次数耗尽",
    "locked": "未解锁",
    "unknown": "待确认",
}


@dataclass
class ScanResult:
    observations: list[dict] = field(default_factory=list)
    pages: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _brief(page: PageObservation) -> str:
    return " / ".join(STATUS_LABEL.get(r.status, r.status) for r in page.rows)


def scan_all(ctx, ui: AdventureUI, catalog: dict, rt=None) -> ScanResult:
    """逐页扫描。只做打开/切页签/滚动/截图，绝不点击开始、次数+、立即完成或中止。"""
    result = ScanResult()
    ui.ensure_open()
    items = catalog["items"]
    tab_labels = {t["index"]: t["label"] for t in catalog["tabs"]}
    tabs = sorted({it["tab"] for it in items})

    for step, tab in enumerate(tabs):
        if rt is not None:
            rt.check_cancel()
            rt.progress(4 + step / len(tabs) * 91, f"扫描页签 {tab}/9：{tab_labels.get(tab, '')}")
        this_tab = sorted([it for it in items if it["tab"] == tab], key=lambda x: x["ordinal"])
        n = len(this_tab)

        ui.select_tab(tab)
        ui.list_top()
        top = parse_page(ui.frame(), ctx.matcher, ctx.threshold)
        if any(r.status == "unknown" for r in top.rows):
            # 异常高光或惯性可能让某一行暂时认不出，额外等一帧再读；仍异常则留证。
            import time

            time.sleep(1.2)
            top = parse_page(ui.frame(), ctx.matcher, ctx.threshold)
            if any(r.status == "unknown" for r in top.rows):
                ctx.save_shot(f"adv_scan_unknown_tab{tab}_top")
        if n <= 3:
            bottom = top
        else:
            ui.list_bottom()
            bottom = parse_page(ui.frame(), ctx.matcher, ctx.threshold)
            if any(r.status == "unknown" for r in bottom.rows):
                import time

                time.sleep(1.2)
                bottom = parse_page(ui.frame(), ctx.matcher, ctx.threshold)
                if any(r.status == "unknown" for r in bottom.rows):
                    ctx.save_shot(f"adv_scan_unknown_tab{tab}_bottom")
        merged = merge_pages(top, bottom, n)
        result.pages[str(tab)] = {
            "label": tab_labels.get(tab, ""),
            "top": [r.as_dict() for r in top.rows],
            "bottom": [r.as_dict() for r in bottom.rows],
            "items": [{"item_id": it["id"], "status": r.status, "remaining_attempts": r.remaining_attempts}
                      for it, r in zip(this_tab, merged)],
        }
        for item, row in zip(this_tab, merged):
            result.observations.append(
                {
                    "item_id": item["id"],
                    "ordinal": item["ordinal"],
                    "status": row.status,
                    "slot": row.slot,
                    "confidence": row.confidence,
                    "evidence": row.evidence,
                    "remaining_attempts": row.remaining_attempts,
                }
            )
            if row.status == "unknown":
                result.warnings.append(
                    f"{item['id']}（{item.get('title') or item['world_id']}）状态未知，已保留上次已知值"
                )
        if rt is not None:
            rt.log(
                f"页签 {tab}〔{tab_labels.get(tab, '')}〕：顶屏 {_brief(top)}；底屏 {_brief(bottom)} → {n} 项",
                data={"tab": tab, "items": [(it["id"], r.status) for it, r in zip(this_tab, merged)]},
            )
    if rt is not None:
        rt.progress(96, "写回状态数据库")
    return result
