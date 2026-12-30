"""本地诊断包导出：日志、任务事件与可选失败截图，不上传、不读账号凭据。"""
from __future__ import annotations

import importlib.metadata
import json
import os
import platform
import re
import uuid
import zipfile
from datetime import datetime
from pathlib import Path

from .version import __version__


def _redact_text(text: str, root: str) -> str:
    if not isinstance(text, str):
        return text
    text = text.replace(root, "<APP_ROOT>").replace(root.replace("\\", "/"), "<APP_ROOT>")
    text = re.sub(r"(?i)[A-Z]:[\\/]+Users[\\/]+[^\\/\s\"']+", "<USER_HOME>", text)
    text = re.sub(r"(?i)\b(wxid_[A-Za-z0-9_]+)\b", "<WECHAT_ID>", text)
    text = re.sub(r"(?i)(?:token|password|cookie|authorization)\s*[:=]\s*[^\s,;]+", "<REDACTED>", text)
    return text


def _redact(obj, root: str, depth=0):
    if depth > 8:
        return "<DEPTH_LIMIT>"
    if isinstance(obj, str):
        return _redact_text(obj[:30000], root)
    if isinstance(obj, list):
        return [_redact(v, root, depth + 1) for v in obj[:5000]]
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if re.search(r"(?i)password|cookie|token|secret|credential|qr", str(k)):
                out[k] = "<REDACTED>"
            else:
                out[k] = _redact(v, root, depth + 1)
        return out
    return obj


def _tail(path: Path, limit: int) -> str:
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - limit))
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


def export_diagnostics(service, *, task_id: str | None = None, include_shots: bool = False,
                       note: str = "", output_dir: str | Path | None = None) -> dict:
    root = str(Path(service.logs_dir).resolve().parent)
    out_dir = Path(output_dir or Path(service.logs_dir) / "diagnostics")
    out_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now().astimezone()
    stamp = now.strftime("%Y%m%d_%H%M%S")
    filename = f"pvz2_diagnostics_v{__version__}_{stamp}_{uuid.uuid4().hex[:6]}.zip"
    out_path = out_dir / filename
    tasks = []
    store = service.store
    if task_id:
        task = store.get_task(str(task_id), with_events=True)
        if not task:
            raise ValueError("找不到要导出的任务")
        selected = [task]
    else:
        recent = store.list_tasks(limit=20)
        selected = []
        for t in recent:
            if t.get("status") in ("failed", "cancelled") or len(selected) < 1:
                full = store.get_task(t["id"], with_events=True)
                if full:
                    selected.append(full)
            if len(selected) >= 6:
                break
        # 其余任务只放摘要，避免把完整历史/大结果无界装入诊断包。
        tasks = [_redact(t, root) for t in recent[:20]]
    for full in selected:
        ev = full.get("events") or []
        full = dict(full)
        full["events_total"] = full.pop("event_count", len(ev))
        full["events_truncated"] = len(ev) > 800
        full["events"] = [_redact(e, root) for e in ev[-800:]]
        tasks.append(_redact(full, root))
    deps = {}
    for name in ("numpy", "opencv-python", "Pillow"):
        try: deps[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            deps[name] = "not installed"
    update_status = {}
    try:
        update_status = service.updater.status()
    except Exception:
        pass
    game = service.config.get("game", {}) or {}
    report = {
        "schema": 1, "generated_at": now.isoformat(timespec="seconds"), "app_version": __version__,
        "python": platform.python_version(), "platform": platform.platform(), "dependencies": deps,
        "game": {"package": game.get("package"), "login_mode": game.get("login_mode")},
        "active_task": (store.active_task() or {}).get("id"),
        "update": update_status,
        "log_retention": getattr(service, "log_retention_state", {}),
        "user_note": note[:4000],
        "privacy": "本包由用户主动导出，仅含本机诊断文本/选定失败截图；不含密码、Cookie或授权令牌。不要公开分享未检查的截图。",
    }
    files = {}
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        z.writestr("report.json", json.dumps(_redact(report, root), ensure_ascii=False, indent=2))
        z.writestr("tasks.json", json.dumps(_redact(tasks, root), ensure_ascii=False, indent=2))
        z.writestr("README_诊断包.txt", "花园事务台诊断包\n由用户在本地主动导出；默认仅含文字日志。\n不要把带账号昵称/二维码的截图公开到互联网。\n")
        logs = Path(service.logs_dir)
        for name in ("web_server.log",):
            p = logs / name
            if p.is_file():
                files["logs/"+name] = _redact_text(_tail(p, 512 * 1024), root)
        for name in ("apply_error.txt",):
            p = Path(root) / "updates" / name
            if p.is_file():
                files["updates/"+name] = _redact_text(_tail(p, 64 * 1024), root)
        try:
            p = Path(root) / "updates" / "state.json"
            if p.is_file(): files["updates/state.json"] = _redact_text(_tail(p, 64 * 1024), root)
        except OSError:
            pass
        for arc, text in files.items():
            z.writestr(arc, text)
        shot_count = 0
        if include_shots:
            shots = logs / "shots"
            risky = re.compile(r"(?i)(fail|error|mismatch|not_found|timeout|blocked|unexpected|exception|radish|lineup)")
            excluded = re.compile(r"(?i)(login|wechat|qq_|qr|bind_device|scan)")
            candidates = []
            if shots.is_dir():
                for p in shots.iterdir():
                    if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg") and risky.search(p.name) and not excluded.search(p.name):
                        candidates.append((p.stat().st_mtime, p))
            for _, p in sorted(candidates, reverse=True)[:12]:
                z.write(p, "logs/shots/" + p.name)
                shot_count += 1
    return {"filename": filename, "path": str(out_path), "download_url": f"/api/diagnostics/file/{filename}",
            "size": out_path.stat().st_size, "task_count": len(tasks), "screenshot_count": shot_count,
            "note_included": bool(note), "created_at": now.isoformat(timespec="seconds")}


def resolve_export(service, filename: str) -> Path:
    if not re.fullmatch(r"pvz2_diagnostics_v[0-9.]+\_\d{8}_\d{6}_[0-9a-f]{6}\.zip", filename):
        raise ValueError("诊断包文件名无效")
    root = (Path(service.logs_dir) / "diagnostics").resolve()
    path = (root / filename).resolve()
    if path.parent != root or not path.is_file():
        raise FileNotFoundError("诊断包不存在或已清理")
    return path
