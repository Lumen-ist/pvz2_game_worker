"""一键启动花园事务台（后端 + 静态前端）。

正常由桌面快捷方式用 pythonw.exe 运行：无黑色控制台窗口，已在运行则只打开
浏览器，否则在后台拉起单设备任务服务和网页，再打开页面。只用标准库。

默认只启动控制台、不接管游戏；用户在网页「选择登录方式」后才启动/接管。
需要显式无人值守时加 ``--open-game``（可配 ``--login-mode official|taptap``）。
诊断可运行: python tools/launch_console.py --no-browser
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pvz2.login_methods import DEFAULT_LOGIN_MODE, LOGIN_METHODS

DEFAULT_PORT = 8765


def message_box(text: str, error: bool = False):
    if os.name != "nt":
        return
    try:
        ctypes.windll.user32.MessageBoxW(0, str(text), "花园事务台", 0x10 if error else 0x40)
    except Exception:
        pass


def healthy(port: int, timeout: float = 0.9) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/overview", timeout=timeout) as response:
            if response.status != 200:
                return False
            data = json.loads(response.read())
            return bool(data.get("ok")) and "adventure" in data and "coinfarm" in data
    except (OSError, urllib.error.URLError, ValueError, TimeoutError):
        return False


def log_tail(path: Path, limit: int = 1200) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[-limit:]
    except OSError:
        return ""


def enqueue_open_game(port: int, login_mode: str = DEFAULT_LOGIN_MODE):
    """显式请求后才在后台排队执行「启动/接管游戏到稳定主界面」。"""
    base = f"http://127.0.0.1:{port}"
    try:
        with urllib.request.urlopen(base + "/api/overview", timeout=4) as response:
            overview = json.loads(response.read())
        active = overview.get("active_task")
        if active:
            print(f"已有任务 {active.get('id')} {active.get('feature')}.{active.get('action')} 正在执行，未重复提交。")
            return active
        # 显式无人值守入口和网页选择保持同一语义：本次选择同时作为服务运行期默认，
        # 后续自动任务需要开游戏时沿用；仍不写回 config.json，下次启动重新询问。
        mode_request = urllib.request.Request(
            base + "/api/system/login-mode", data=json.dumps({"login_mode": login_mode}, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        with urllib.request.urlopen(mode_request, timeout=8) as response:
            json.loads(response.read())
        data = json.dumps({"login_mode": login_mode}, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            base + "/api/system/open-game", data=data,
            headers={"Content-Type": "application/json"}, method="POST",
        )
        with urllib.request.urlopen(request, timeout=8) as response:
            payload = json.loads(response.read())
        task = payload.get("task") or {}
        (ROOT / "data" / "quick_start.json").write_text(json.dumps({
            "task_id": task.get("id"), "submitted_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "url": base + "/", "login_mode": login_mode,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已提交游戏启动/接管任务：{task.get('id')}（登录方式 {login_mode}；后台等待 PvZ 到稳定主界面）")
        return task
    except Exception as exc:
        print(f"网页服务已启动，但提交游戏启动任务失败：{exc}。可在网页点「启动 / 接管游戏」。")
        return None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=int(os.environ.get("PVZ2_WEB_PORT", DEFAULT_PORT)))
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--no-game", action="store_true",
                        help="兼容旧参数：不自动接管游戏（现在也是默认行为）")
    parser.add_argument("--open-game", action="store_true",
                        help="显式请求：控制台就绪后立即提交启动/接管任务，并按 --login-mode 登录")
    parser.add_argument("--login-mode", default=DEFAULT_LOGIN_MODE,
                        choices=[m.id for m in LOGIN_METHODS],
                        help="与 --open-game 配套的登录方式；默认微信登录（应用宝渠道）")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    auto_open_game = bool(args.open_game and not args.no_game)
    port = args.port
    url = f"http://127.0.0.1:{port}/"
    logs_dir = ROOT / "logs"
    data_dir = ROOT / "data"
    logs_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / "web_server.log"
    pid_path = data_dir / "web_server.pid"

    if healthy(port):
        if not args.no_browser:
            webbrowser.open(url, new=2)
        print(f"花园事务台已在运行：{url}")
        if auto_open_game:
            enqueue_open_game(port, args.login_mode)
        else:
            print("未自动接管游戏；请打开页面选择登录方式后再启动。")
        return 0

    # 已由 updater 下载并通过 SHA-256 校验的代码补丁，在拉起新后端前应用。
    # 必须先于新进程导入 pvz2：pythonw 本身只负责启动/重启，不运行业务代码。
    try:
        from tools.update_bootstrap import apply_pending_update

        applied = apply_pending_update(ROOT)
        if applied:
            print(f"本次启动已应用更新 v{applied}。")
    except Exception as exc:
        try:
            err_dir = ROOT / "updates"
            err_dir.mkdir(exist_ok=True)
            (err_dir / "apply_error.txt").write_text(
                f"{datetime.now().astimezone().isoformat(timespec='seconds')} 应用更新失败，继续使用旧版本：{exc}\n",
                encoding="utf-8",
            )
        except OSError:
            pass

    # pythonw.exe 位于当前解释器旁时优先用它，保证桌面双击不闪控制台。
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    child_exe = str(pythonw if os.name == "nt" and pythonw.exists() else exe)
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    cmd = [child_exe, "-u", "-m", "pvz2.server", "--port", str(port)]
    flags = 0
    if os.name == "nt":
        flags = (getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
                 | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200))
    with open(log_path, "ab", buffering=0) as log:
        stamp = datetime.now().astimezone().isoformat(timespec="seconds")
        log.write(f"\n[{stamp}] quick launch: {' '.join(cmd)}\n".encode("utf-8"))
        # 当脚本从其他自动化作业中测试时尽量脱离其 Job；桌面启动无此限制。
        spawned = None
        for attempt_flags in ([flags | 0x01000000, flags] if os.name == "nt" else [flags]):
            try:
                spawned = subprocess.Popen(
                    cmd, cwd=str(ROOT), env=env, stdin=subprocess.DEVNULL, stdout=log,
                    stderr=subprocess.STDOUT, creationflags=attempt_flags, close_fds=True,
                )
                break
            except OSError:
                spawned = None
        if spawned is None:
            msg = f"无法启动后端。请确认 Python 可用。\n日志：{log_path}"
            if not args.no_browser:
                message_box(msg, error=True)
            print(msg)
            return 1
    deadline = time.monotonic() + 25.0
    while time.monotonic() < deadline:
        if healthy(port):
            pid_path.write_text(json.dumps({
                "pid": spawned.pid, "port": port, "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "command": cmd, "log": str(log_path),
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            if auto_open_game:
                enqueue_open_game(port, args.login_mode)
            if not args.no_browser:
                webbrowser.open(url, new=2)
            print(f"花园事务台已启动：{url}（后台 PID {spawned.pid}）")
            if not auto_open_game:
                print("默认不自动接管游戏；请在网页选择本次登录方式后启动。")
            return 0
        code = spawned.poll()
        if code is not None and not healthy(port):
            break
        time.sleep(0.25)
    tail = log_tail(log_path)
    msg = f"花园事务台启动失败或超时。\n日志：{log_path}\n\n{tail}"
    if not args.no_browser:
        message_box(msg, error=True)
    print(msg)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
