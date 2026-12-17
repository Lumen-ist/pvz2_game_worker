"""本机运行日志保留策略：按天保留 + 总大小上限，只处理白名单内的日志/截图。"""
from __future__ import annotations

import os
import time
from datetime import datetime
from pathlib import Path

DEFAULT_POLICY = {
    "enabled": True,
    "keep_days": 7,
    "max_total_mb": 512,
    "protect_minutes": 15,
    "interval_minutes": 360,
    "initial_delay_seconds": 3,
}
ARTIFACT_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".log", ".txt", ".html", ".json"}


def normalized_policy(config_or_policy: dict | None) -> dict:
    raw = (config_or_policy or {}).get("log_retention", config_or_policy or {})
    out = dict(DEFAULT_POLICY)
    if isinstance(raw, dict):
        for key in out:
            if key in raw:
                out[key] = raw[key]
    try:
        out["enabled"] = bool(out["enabled"])
        out["keep_days"] = max(0.0, float(out["keep_days"]))
        out["max_total_mb"] = max(1.0, float(out["max_total_mb"]))
        out["protect_minutes"] = max(0.0, float(out["protect_minutes"]))
        out["interval_minutes"] = max(1.0, float(out["interval_minutes"]))
        out["initial_delay_seconds"] = max(0.0, float(out["initial_delay_seconds"]))
    except (TypeError, ValueError):
        return dict(DEFAULT_POLICY)
    return out


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


def _eligible_files(logs_dir: Path) -> list[dict]:
    """仅 logs 顶层已知日志/图片扩展 + logs/shots 直接子文件；不递归、不跟符号链接。"""
    result: list[dict] = []
    if not logs_dir.is_dir():
        return result
    seen = set()
    candidates: list[Path] = []
    for path in logs_dir.iterdir():
        if path.is_file() and not path.is_symlink() and path.suffix.lower() in ARTIFACT_EXTENSIONS:
            candidates.append(path)
    shots = logs_dir / "shots"
    if shots.is_dir() and not shots.is_symlink():
        for path in shots.iterdir():
            if path.is_file() and not path.is_symlink() and path.suffix.lower() in ARTIFACT_EXTENSIONS:
                candidates.append(path)
    for path in candidates:
        try:
            resolved = path.resolve(strict=True)
            resolved.relative_to(logs_dir.resolve(strict=True))
            if resolved in seen:
                continue
            seen.add(resolved)
            st = path.stat()
            result.append({"path": path, "relative": str(path.relative_to(logs_dir)).replace("\\", "/"),
                           "size": int(st.st_size), "mtime": float(st.st_mtime)})
        except (OSError, ValueError):
            continue
    return result


def clean_logs(logs_dir: str | os.PathLike, policy: dict | None = None, *,
               now: float | None = None, dry_run: bool = False) -> dict:
    """执行一次清理。先按 mtime 删除超过 keep_days 的；再从新到旧保留到 max_total_mb。

    protect_minutes 内的新证据不删（即使总大小暂时超过上限）；单次清理只 unlink 白名单普通文件，
    不 rm -rf 目录、不碰 data/refs/assets/docs，也不按模糊文件名删除。
    """
    logs_dir = Path(logs_dir)
    policy = normalized_policy(policy)
    now_ts = time.time() if now is None else float(now)
    artifacts = _eligible_files(logs_dir)
    for a in artifacts:
        a["stamp"] = _iso(a["mtime"])
    before_bytes = sum(a["size"] for a in artifacts)
    age_cutoff = now_ts - policy["keep_days"] * 86400.0
    protected_after = now_ts - policy["protect_minutes"] * 60.0
    decisions: dict[str, str] = {}
    # 1) 超过保留天数（仍在保护窗内的新文件永不因 age 删除）
    for a in artifacts:
        if a["mtime"] < protected_after and a["mtime"] < age_cutoff:
            decisions[a["relative"]] = "older_than_keep_days"
    # 2) 剩余文件按 mtime 新的优先装进容量上限；保护窗内文件必留，可能暂时超额。
    kept_bytes = 0
    cap_bytes = policy["max_total_mb"] * 1024 * 1024
    ordered = sorted(artifacts, key=lambda a: (a["mtime"], a["relative"]), reverse=True)
    for a in ordered:
        if a["relative"] in decisions:
            continue
        size = a["size"]
        if a["mtime"] >= protected_after:
            kept_bytes += size
        elif kept_bytes + size <= cap_bytes:
            kept_bytes += size
        else:
            decisions[a["relative"]] = "over_max_total_mb"
    removed, errors = [], []
    for a in artifacts:
        reason = decisions.get(a["relative"])
        if not reason:
            continue
        entry = {"path": a["relative"], "size": a["size"], "mtime": a["stamp"], "reason": reason}
        if not dry_run:
            try:
                a["path"].unlink()
            except OSError as exc:
                errors.append({"path": a["relative"], "error": str(exc)})
                continue
        removed.append(entry)
    freed = sum(x["size"] for x in removed)
    reasons = {}
    for x in removed:
        reasons[x["reason"]] = reasons.get(x["reason"], 0) + 1
    protected = [a for a in artifacts if a["mtime"] >= protected_after and a["relative"] not in decisions]
    after_count = len(artifacts) - len(removed)
    after_bytes = before_bytes - freed
    return {
        "generated_at": _iso(now_ts), "logs_dir": str(logs_dir), "dry_run": bool(dry_run),
        "policy": {k: policy[k] for k in ("enabled", "keep_days", "max_total_mb", "protect_minutes",
                                          "interval_minutes", "initial_delay_seconds")},
        "before": {"files": len(artifacts), "bytes": before_bytes},
        "after": {"files": after_count, "bytes": after_bytes},
        "deleted_count": 0 if dry_run else len(removed),
        "would_delete_count": len(removed) if dry_run else 0,
        "freed_bytes": 0 if dry_run else freed,
        "would_free_bytes": freed if dry_run else 0,
        "by_reason": reasons, "removed": removed, "errors": errors,
        "protected_recent": {"files": len(protected), "bytes": sum(a["size"] for a in protected)},
        "over_cap_after": after_bytes > cap_bytes if not dry_run else before_bytes - freed > cap_bytes,
    }


def report_summary(report: dict) -> dict:
    """API/日志展示用的紧凑报告（不含几百条 removed 路径）。"""
    out = {k: v for k, v in report.items() if k != "removed"}
    out["removed_sample"] = [x["path"] for x in report.get("removed", [])[-5:]]
    return out
