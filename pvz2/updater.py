"""应用内同步更新：读取 GitHub Release 的 latest.json，校验并暂存代码补丁。

只更新程序目录（pvz2/web/assets/tools），永不改写 data/logs/config.json 与内置 Python。
下载先进入 updates/staging，由 tools/update_bootstrap.py 在重启时原子替换并支持回滚。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
import urllib.request
import uuid
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from urllib.parse import urljoin, urlparse

from .version import __version__

DEFAULT_MANIFEST_URL = "https://github.com/Lumen-ist/pvz2_game_worker/releases/latest/download/latest.json"
ALLOWED_PREFIXES = ("pvz2/", "web/", "assets/", "tools/")
MAX_MANIFEST_BYTES = 2 * 1024 * 1024


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _semver(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d+\.\d+\.\d+", value.strip()):
        raise ValueError("版本号必须是 x.y.z")
    return tuple(int(x) for x in value.strip().split("."))


def validate_manifest(data: dict, base_url: str = "") -> dict:
    if not isinstance(data, dict) or data.get("schema") != 1:
        raise ValueError("更新清单格式不支持")
    version = str(data.get("version") or "").strip()
    _semver(version)
    app = data.get("app")
    if not isinstance(app, dict):
        raise ValueError("更新清单缺少 app")
    url = urljoin(base_url, str(app.get("url") or ""))
    parsed = urlparse(url)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise ValueError("更新包地址无效")
    sha = str(app.get("sha256") or "").lower()
    if not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise ValueError("更新包 sha256 无效")
    size = app.get("size")
    if size is not None and (not isinstance(size, int) or size <= 0):
        raise ValueError("更新包 size 无效")
    return {"schema": 1, "version": version, "notes": str(data.get("notes") or ""),
            "published_at": str(data.get("published_at") or ""),
            "app": {"url": url, "sha256": sha, "size": size}}


def _safe_members(z, version: str):
    members = []
    total = 0
    for info in z.infolist():
        name = info.filename.replace("\\", "/")
        path = PurePosixPath(name)
        if info.is_dir():
            continue
        if path.is_absolute() or ".." in path.parts or ":" in name or not any(name.startswith(p) for p in ALLOWED_PREFIXES):
            raise ValueError(f"更新包含不允许的路径：{name}")
        if info.file_size < 0 or len(members) >= 5000:
            raise ValueError("更新包文件数量异常")
        total += info.file_size
        if total > 300 * 1024 * 1024:
            raise ValueError("更新包解压后过大")
        if (info.external_attr >> 16) & 0o170000 == 0o120000:
            raise ValueError("更新包不允许符号链接")
        members.append((name, info))
    if not members or not any(n == "pvz2/version.py" for n, _ in members):
        raise ValueError("更新包不是完整应用代码包")
    return members


class UpdateManager:
    def __init__(self, root, config: dict, *, version: str = __version__, logger=None):
        self.root = Path(root).resolve()
        self.cfg = dict(config.get("update") or {})
        self.version = version
        self.logger = logger or (lambda *a, **k: None)
        self.manifest_url = os.environ.get("PVZ_UPDATE_URL") or self.cfg.get("manifest_url") or DEFAULT_MANIFEST_URL
        self.allow_http = bool(self.cfg.get("allow_http_for_tests", False))
        self.dir = self.root / "updates"
        self.state_path = self.dir / "state.json"
        self.pending_path = self.dir / "pending.json"
        self._lock = threading.RLock()
        self._state = {"checked_at": None, "latest_version": None, "notes": "", "update_available": False,
                       "error": "", "restart_required": False, "downloaded_version": None}
        try:
            saved = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                self._state.update(saved)
        except (OSError, ValueError):
            pass
        self._thread = None

    def _save(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.state_path)

    def status(self) -> dict:
        with self._lock:
            out = {"current_version": self.version, "manifest_url": self.manifest_url,
                   "enabled": bool(self.cfg.get("enabled", True)), "busy": False, **self._state}
            pending = self._read_pending()
            if pending:
                out["downloaded_version"] = pending.get("version")
                out["restart_required"] = True
            return out

    def _read_pending(self):
        try:
            data = json.loads(self.pending_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) and _semver(data.get("version", "")) else None
        except (OSError, ValueError):
            return None

    def _url_ok(self, url):
        scheme = urlparse(url).scheme
        return scheme == "https" or (scheme == "http" and (self.allow_http or urlparse(url).hostname in ("127.0.0.1", "localhost")))

    def check(self, *, download: bool | None = None) -> dict:
        if download is None:
            download = bool(self.cfg.get("auto_download", True))
        with self._lock:
            self._state.update(checked_at=_now(), error="")
            try:
                req = urllib.request.Request(self.manifest_url, headers={"User-Agent": "pvz2-game-worker-updater", "Cache-Control": "no-cache"})
                with urllib.request.urlopen(req, timeout=float(self.cfg.get("check_timeout_seconds", 8))) as resp:
                    raw = resp.read(MAX_MANIFEST_BYTES + 1)
                if len(raw) > MAX_MANIFEST_BYTES:
                    raise ValueError("更新清单过大")
                manifest = validate_manifest(json.loads(raw.decode("utf-8")), self.manifest_url)
                if not self._url_ok(manifest["app"]["url"]):
                    raise ValueError("更新包必须使用 HTTPS")
                newer = _semver(manifest["version"]) > _semver(self.version)
                self._state.update(latest_version=manifest["version"], notes=manifest["notes"],
                                   update_available=newer, published_at=manifest.get("published_at", ""))
                self._manifest = manifest
                self._save()
                if newer and download:
                    return self._download_locked(manifest)
            except Exception as exc:
                self._state.update(error=f"检查更新失败：{exc}")
                try: self._save()
                except OSError: pass
            return self.status()

    def _download_locked(self, manifest):
        app = manifest["app"]
        self.dir.mkdir(parents=True, exist_ok=True)
        tmpdir = self.dir / "tmp"
        tmpdir.mkdir(exist_ok=True)
        tmp_zip = tmpdir / f"download-{uuid.uuid4().hex}.zip"
        try:
            req = urllib.request.Request(app["url"], headers={"User-Agent": "pvz2-game-worker-updater"})
            digest = hashlib.sha256()
            size = 0
            max_bytes = int(self.cfg.get("max_download_mb", 80)) * 1024 * 1024
            with urllib.request.urlopen(req, timeout=float(self.cfg.get("download_timeout_seconds", 120))) as resp, open(tmp_zip, "wb") as out:
                while True:
                    chunk = resp.read(1024 * 256)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > max_bytes:
                        raise ValueError("更新包超过大小限制")
                    digest.update(chunk)
                    out.write(chunk)
            if digest.hexdigest().lower() != app["sha256"]:
                raise ValueError("更新包 SHA-256 校验失败")
            if app.get("size") is not None and size != app["size"]:
                raise ValueError("更新包大小与清单不一致")
            staging = self.dir / "staging"
            if staging.exists():
                shutil.rmtree(staging)
            target = staging / manifest["version"]
            target.mkdir(parents=True)
            with zipfile.ZipFile(tmp_zip) as z:
                if z.testzip() is not None:
                    raise ValueError("更新包 ZIP 损坏")
                for name, info in _safe_members(z, manifest["version"]):
                    dest = (target / name).resolve()
                    if target.resolve() not in dest.parents:
                        raise ValueError("非法更新路径")
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(info) as src, open(dest, "wb") as dst:
                        shutil.copyfileobj(src, dst)
            version_text = (target / "pvz2" / "version.py").read_text(encoding="utf-8")
            m = re.search(r'__version__\s*=\s*"([^"]+)"', version_text)
            if not m or m.group(1) != manifest["version"]:
                raise ValueError("更新包版本与清单不一致")
            pending = {"version": manifest["version"], "sha256": app["sha256"], "staged": f"staging/{manifest['version']}",
                       "downloaded_at": _now(), "notes": manifest["notes"]}
            pp = self.pending_path.with_suffix(".tmp")
            pp.write_text(json.dumps(pending, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(pp, self.pending_path)
            self._state.update(downloaded_version=manifest["version"], restart_required=True, error="")
            self._save()
            self.logger(f"✨ 新版本 v{manifest['version']} 已下载并校验，重启花园事务台后生效")
        except Exception as exc:
            self._state.update(error=f"下载更新失败：{exc}")
            try: self._save()
            except OSError: pass
        finally:
            try: tmp_zip.unlink()
            except OSError: pass
        return self.status()

    def start_background_check(self):
        if not bool(self.cfg.get("enabled", True)) or not bool(self.cfg.get("auto_check", True)):
            return None
        if self._thread and self._thread.is_alive():
            return self._thread
        def run():
            if self._stop_wait(float(self.cfg.get("startup_delay_seconds", 2.0))):
                return
            self.check()
        self._thread = threading.Thread(target=run, name="pvz-app-updater", daemon=True)
        self._thread.start()
        return self._thread

    def _stop_wait(self, seconds):
        # 用 Event 等待便于测试快速取消；正常关闭最多等一个延迟。
        event = getattr(self, "_stop_event", None)
        if event is None:
            time.sleep(seconds)
            return False
        return event.wait(seconds)

    def stop(self):
        event = getattr(self, "_stop_event", None)
        if event is not None:
            event.set()
