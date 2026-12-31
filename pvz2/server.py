"""本地控制台 HTTP 服务（只用 Python 标准库，无额外 Web 依赖）。

启动：
    python -m pvz2.server --port 8765
浏览器打开 http://127.0.0.1:8765/
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from .app import AppService, ROOT
from .version import __version__

WEB_ROOT = Path(ROOT) / "web"
ASSET_ROOT = Path(ROOT) / "assets"
ALLOWED_STATIC = (WEB_ROOT, ASSET_ROOT)


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class Handler(BaseHTTPRequestHandler):
    server_version = "PvZ2LocalConsole/1.0"

    @property
    def service(self) -> AppService:
        return self.server.service  # type: ignore[attr-defined]

    def log_message(self, fmt, *args):
        # 不把每个静态轮询都打到终端；错误由应用自身记录。
        if os.environ.get("PVZ_WEB_ACCESS_LOG"):
            sys.stderr.write("[http] " + (fmt % args) + "\n")

    def _send(self, status: int, data: bytes, content_type: str, extra: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, status: int, obj):
        data = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send(status, data, "application/json; charset=utf-8")

    def _body(self):
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            raise ApiError(400, "无效的 Content-Length")
        if length > 1_000_000:
            raise ApiError(413, "请求体过大")
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        try:
            obj = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ApiError(400, "请求体必须是 JSON")
        if not isinstance(obj, dict):
            raise ApiError(400, "请求体必须是 JSON 对象")
        return obj

    def _static(self, path: str, head_only: bool = False):
        rel = unquote(path).lstrip("/")
        if rel == "":
            candidate = WEB_ROOT / "index.html"
        elif rel.startswith("assets/"):
            candidate = Path(ROOT) / rel
        elif rel.startswith("web/"):
            candidate = Path(ROOT) / rel
        else:
            raise ApiError(404, "Not found")
        try:
            resolved = candidate.resolve(strict=True)
        except FileNotFoundError:
            raise ApiError(404, "Not found")
        if not any(resolved.is_relative_to(base.resolve()) for base in ALLOWED_STATIC):
            raise ApiError(403, "Forbidden")
        if not resolved.is_file():
            raise ApiError(404, "Not found")
        ctype = mimetypes.guess_type(str(resolved))[0] or "application/octet-stream"
        if resolved.suffix.lower() in (".html", ".htm"):
            ctype = "text/html; charset=utf-8"
        elif resolved.suffix.lower() in (".js", ".mjs"):
            ctype = "text/javascript; charset=utf-8"
        elif resolved.suffix.lower() == ".css":
            ctype = "text/css; charset=utf-8"
        elif resolved.suffix.lower() == ".svg":
            ctype = "image/svg+xml"
        data = resolved.read_bytes()
        self._send(200, b"" if head_only else data, ctype)

    def do_GET(self):
        try:
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)
            if path == "/api/health":
                self._json(200, {
                    "ok": True, "version": __version__, "time": self.service.overview()["generated_at"],
                    "service": "pvz2-local-console", "mumu_found": bool(self.service.mumu_paths),
                })
            elif path == "/api/overview":
                self._json(200, self.service.overview())
            elif path == "/api/update/status":
                self._json(200, {"ok": True, **self.service.update_status()})
            elif m := re.fullmatch(r"/api/diagnostics/file/(pvz2_diagnostics_v[0-9.]+_\d{8}_\d{6}_[0-9a-f]{6}\.zip)", path):
                from .diagnostics_export import resolve_export
                try:
                    resolved = resolve_export(self.service, m.group(1))
                except (ValueError, FileNotFoundError) as exc:
                    raise ApiError(404, str(exc))
                self._send(200, resolved.read_bytes(), "application/zip",
                           {"Content-Disposition": f'attachment; filename="{resolved.name}"'})
            elif path == "/api/login-methods":
                self._json(200, {"ok": True, **self.service.login_options()})
            elif path == "/api/catalog":
                self._json(200, {"ok": True, "catalog": self.service.store.catalog})
            elif path == "/api/adventure-plan-templates":
                self._json(200, {"ok": True, "templates": self.service.store.list_adventure_plan_templates()})
            elif path == "/api/tasks":
                def q_int(name, default=None):
                    raw = (query.get(name) or [None])[0]
                    if raw in (None, ""):
                        return default
                    try:
                        return int(raw)
                    except ValueError:
                        raise ApiError(400, f"{name} 必须是整数")
                limit = q_int("limit", 100)
                offset = q_int("offset", 0)
                if not 1 <= limit <= 500:
                    raise ApiError(400, "limit 必须在 1..500 之间")
                if offset < 0:
                    raise ApiError(400, "offset 不能小于 0")
                feature = (query.get("feature") or [None])[0] or None
                tasks = self.service.store.list_task_summaries(limit=limit, offset=offset, feature=feature)
                self._json(200, {
                    "ok": True, "tasks": tasks, "total": self.service.store.count_tasks(feature),
                    "limit": limit, "offset": offset,
                })
            elif m := re.fullmatch(r"/api/tasks/([a-f0-9]+)", path):
                def q_int(name, default=None):
                    raw = (query.get(name) or [None])[0]
                    if raw in (None, ""):
                        return default
                    try:
                        return int(raw)
                    except ValueError:
                        raise ApiError(400, f"{name} 必须是整数")
                limit = q_int("limit", None)
                before_id = q_int("before_id", None)
                after_id = q_int("after_id", None)
                if before_id is not None and after_id is not None:
                    raise ApiError(400, "before_id 与 after_id 不能同时使用")
                if limit is not None and not 1 <= limit <= 5000:
                    raise ApiError(400, "limit 必须在 1..5000 之间")
                task = self.service.store.get_task(
                    m.group(1), with_events=True, events_limit=limit,
                    before_event_id=before_id, after_event_id=after_id,
                )
                if task is None:
                    raise ApiError(404, "任务不存在")
                matched_total = self.service.store.count_events(task["id"], before_id=before_id, after_id=after_id)
                task["event_page"] = {
                    "total": task["event_count"],
                    "matched": matched_total,
                    "returned": len(task["events"]),
                    "has_more": len(task["events"]) < matched_total,
                    "before_id": before_id,
                    "after_id": after_id,
                }
                self._json(200, {"ok": True, "task": task})
            elif path.startswith("/api/"):
                raise ApiError(404, "接口不存在")
            else:
                self._static(path)
        except ApiError as exc:
            self._json(exc.status, {"ok": False, "error": str(exc)})
        except Exception as exc:
            traceback.print_exc()
            self._json(500, {"ok": False, "error": f"服务内部错误：{exc}"})

    def do_HEAD(self):
        try:
            self._static(urlparse(self.path).path, head_only=True)
        except ApiError as exc:
            self._json(exc.status, {"ok": False, "error": str(exc)})

    def do_POST(self):
        try:
            path = urlparse(self.path).path
            body = self._body()
            if path == "/api/adventures/refresh":
                task = self.service.submit("adventure", "scan", {})
                self._json(202, {"ok": True, "task": task})
            elif path == "/api/adventures/claim":
                task = self.service.submit("adventure", "claim", {})
                self._json(202, {"ok": True, "task": task})
            elif path == "/api/signin/run":
                task = self.service.submit("signin", "run", {})
                self._json(202, {"ok": True, "task": task})
            elif path == "/api/friend-like/run":
                task = self.service.submit("friend_like", "run", {})
                self._json(202, {"ok": True, "task": task})
            elif path == "/api/courtyard/run":
                task = self.service.submit("courtyard", "run", {})
                self._json(202, {"ok": True, "task": task})
            elif path == "/api/coinfarm/timing":
                try:
                    info = self.service.set_coinfarm_timing(body.get("tap_gap_ms"))
                except ValueError as exc:
                    raise ApiError(400, str(exc))
                payload = {"ok": True, **info}
                if body.get("trial") is True:
                    payload["task"] = self.service.submit(
                        "coinfarm", "run", {"rounds": 1, "shutdown_after": False,
                                            "timing_trial": {"tap_gap_ms": info["tap_gap_ms"]}})
                self._json(202 if body.get("trial") is True else 200, payload)
            elif path == "/api/coinfarm/run":
                cfg = self.service.config.get("coinfarm", {})
                rounds = body.get("rounds", cfg.get("rounds_default", 0))
                if isinstance(rounds, bool) or not isinstance(rounds, int) or rounds < 0 or rounds > int(cfg.get("rounds_max", 30)):
                    raise ApiError(400, f"rounds 必须是 0（连续直到手动停）或 1..{cfg.get('rounds_max', 30)}")
                if "manual_confirmed" in body or "resume_of" in body:
                    raise ApiError(400, "人工选卡确认状态仅可由探险续跑继承")
                payload = {"rounds": rounds}
                for key in ("shutdown_after", "manual_lineup"):
                    if key in body:
                        if not isinstance(body[key], bool):
                            raise ApiError(400, f"{key} 必须是布尔值")
                        payload[key] = body[key]
                task = self.service.submit("coinfarm", "run", payload)
                self._json(202, {"ok": True, "task": task})
            elif path == "/api/adventures/run":
                ids = body.get("item_ids")
                checked, err = self.service.validate_explore_ids(ids)
                if err:
                    raise ApiError(409, err)
                task = self.service.submit("adventure", "explore", {"item_ids": checked})
                self._json(202, {"ok": True, "task": task})
            elif path == "/api/adventure-plans/save":
                plan = self.service.adventure_plan_save(body.get("steps", []), name=body.get("name"), settings=body.get("settings"))
                self._json(200, {"ok": True, "plan": plan})
            elif path == "/api/adventure-plans/recommend":
                from .adventure.planner import recommend_order
                steps = body.get("steps")
                if steps is None:
                    plan = self.service.store.current_adventure_plan()
                    steps = plan["steps"] if plan else []
                self._json(200, {"ok": True, "steps": recommend_order(steps, self.service.store.catalog)})
            elif path in ("/api/adventure-plans/start", "/api/adventure-plans/pause", "/api/adventure-plans/resume", "/api/adventure-plans/cancel"):
                action = path.rsplit("/", 1)[-1]
                plan = self.service.adventure_plan_action(action, body.get("plan_id"))
                self.service.worker.wake()
                self._json(200, {"ok": True, "plan": plan, "planning": self.service.adventure_plan_payload()})
            elif path == "/api/adventure-plan-templates/save":
                tpl = self.service.adventure_template_save(template_id=body.get("id"), name=body.get("name"),
                                                           steps=body.get("steps"), settings=body.get("settings"))
                self._json(200, {"ok": True, "template": tpl, "templates": self.service.store.list_adventure_plan_templates()})
            elif path == "/api/adventure-plan-templates/delete":
                res = self.service.adventure_template_delete(str(body.get("id") or ""))
                self._json(200, {"ok": True, **res, "templates": self.service.store.list_adventure_plan_templates()})
            elif path == "/api/adventure-plan-templates/apply":
                start = body.get("start", False)
                if not isinstance(start, bool):
                    raise ApiError(400, "start 必须是布尔值")
                res = self.service.adventure_template_apply(str(body.get("id") or ""), start=start)
                self._json(200, {**res, "planning": self.service.adventure_plan_payload()})
            elif path == "/api/system/open-game":
                payload = {}
                if "login_mode" in body and body.get("login_mode") is not None:
                    requested = body.get("login_mode")
                    if not isinstance(requested, str):
                        raise ApiError(400, "login_mode 必须是字符串")
                    payload["login_mode"] = self.service.require_login_mode(requested)
                task = self.service.submit("game", "open_game", payload)
                self._json(202, {"ok": True, "task": task})
            elif path == "/api/system/login-mode":
                requested = body.get("login_mode")
                if not isinstance(requested, str) or not requested.strip():
                    raise ApiError(400, "login_mode 必须是非空字符串")
                info = self.service.set_login_mode(requested)
                self._json(200, {"ok": True, **info})
            elif path == "/api/update/check":
                self._json(200, {"ok": True, **self.service.check_update()})
            elif path == "/api/update/install-restart":
                try:
                    info = self.service.install_update_and_restart()
                except ValueError as exc:
                    raise ApiError(409, str(exc))
                self._json(200, info)
            elif path == "/api/diagnostics/export":
                task_id = body.get("task_id")
                if task_id is not None and not isinstance(task_id, str):
                    raise ApiError(400, "task_id 必须是字符串")
                include_shots = bool(body.get("include_shots", False))
                note = str(body.get("note") or "")
                try:
                    info = self.service.export_diagnostics(task_id=task_id, include_shots=include_shots, note=note)
                except ValueError as exc:
                    raise ApiError(404, str(exc))
                self._json(200, {"ok": True, **info})
            elif m := re.fullmatch(r"/api/tasks/([a-f0-9]+)/cancel", path):
                res = self.service.store.cancel_task(m.group(1))
                if not res.get("ok"):
                    raise ApiError(409, res.get("error", "不能取消"))
                self.service.worker.wake()
                self._json(200, res)
            else:
                raise ApiError(404, "接口不存在")
        except ApiError as exc:
            self._json(exc.status, {"ok": False, "error": str(exc)})
        except ValueError as exc:
            self._json(400, {"ok": False, "error": str(exc)})
        except Exception as exc:
            traceback.print_exc()
            self._json(500, {"ok": False, "error": f"服务内部错误：{exc}"})


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def create_server(host="127.0.0.1", port=8765, db_path=None, start_worker=True, logger=print) -> tuple[LocalServer, AppService]:
    service = AppService(db_path=db_path, start_worker=start_worker, logger=logger)
    httpd = LocalServer((host, int(port)), Handler)
    httpd.service = service  # type: ignore[attr-defined]
    service._server_port = int(httpd.server_address[1])
    return httpd, service


def main(argv=None):
    parser = argparse.ArgumentParser(description="植物大战僵尸2 本地自动化控制台")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db", default=None, help="SQLite 路径（默认 data/pvz2.db）")
    parser.add_argument("--no-worker", action="store_true", help="只启动只读 API，不执行设备任务")
    args = parser.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    httpd, service = create_server(args.host, args.port, args.db, start_worker=not args.no_worker)
    print(f"PVZ2 本地控制台：http://{args.host}:{args.port}/", flush=True)
    print("Ctrl+C 停止。任务只在本机串行执行。", flush=True)
    try:
        httpd.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("\n正在停止 ...", flush=True)
    finally:
        httpd.server_close()
        service.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
