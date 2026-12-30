"""纯标准库更新引导：在新进程导入 pvz2 之前应用已校验的代码补丁。

只覆盖 pvz2/、web/、assets/、tools/；不触碰 data/、logs/、config.json、runtime/、.venv/。
备份到 updates/backup/<版本>/，任何写入失败按记录回滚。下载/校验由 pvz2.updater 完成。
"""
from __future__ import annotations

import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path

PREFIXES = ("pvz2/", "web/", "assets/", "tools/")


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def apply_pending_update(root, *, allow_any_version: bool = False) -> str | None:
    root = Path(root).resolve()
    updates = root / "updates"
    pending_path = updates / "pending.json"
    if not pending_path.is_file():
        return None
    pending = json.loads(pending_path.read_text(encoding="utf-8"))
    version = str(pending.get("version") or "")
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("pending 版本号无效")
    stage = (updates / str(pending.get("staged") or "")).resolve()
    if not _inside(stage, updates / "staging") or stage.name != version or not stage.is_dir():
        raise ValueError("pending 暂存目录无效")
    files = []
    for p in stage.rglob("*"):
        if p.is_file():
            rel = p.relative_to(stage).as_posix()
            if any(rel.startswith(prefix) for prefix in PREFIXES) and not p.is_symlink():
                files.append((rel, p))
    if not any(rel == "pvz2/version.py" for rel, _ in files):
        raise ValueError("暂存更新缺少 pvz2/version.py")
    vertxt = (stage / "pvz2" / "version.py").read_text(encoding="utf-8")
    if not re.search(r'__version__\s*=\s*"' + re.escape(version) + r'"', vertxt):
        raise ValueError("暂存更新版本不一致")
    current = ""
    try:
        current = (root / "pvz2" / "version.py").read_text(encoding="utf-8")
    except OSError:
        pass
    current_ver = (re.search(r'__version__\s*=\s*"([^"]+)"', current) or [None, ""])[1] if current else ""
    if current_ver == version and not allow_any_version:
        # 已经应用过（例如上次切换成功但未来得及清理 pending），只清标记。
        _mark_applied(root, updates, version)
        return version
    backup = updates / "backup" / (current_ver or "unknown")
    backup.mkdir(parents=True, exist_ok=True)
    applied = []
    try:
        for rel, src in files:
            dst = root / rel
            if not _inside(dst, root):
                raise ValueError("更新目标越界")
            existed = dst.exists()
            if existed:
                bak = backup / rel
                bak.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dst, bak)
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_name(dst.name + ".pvznew")
            shutil.copy2(src, tmp)
            os.replace(tmp, dst)
            applied.append((dst, existed))
        _mark_applied(root, updates, version)
        return version
    except Exception:
        for dst, existed in reversed(applied):
            rel = dst.relative_to(root).as_posix()
            try:
                if existed:
                    bak = backup / rel
                    if bak.exists():
                        shutil.copy2(bak, dst)
                elif dst.exists():
                    dst.unlink()
            except OSError:
                pass
        raise


def _mark_applied(root, updates, version):
    state_path = updates / "state.json"
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    state.update(applied_version=version, applied_at=_now(), downloaded_version=None,
                 restart_required=False, update_available=False, error="")
    tmp = state_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, state_path)
    try: (updates / "pending.json").unlink()
    except OSError: pass
