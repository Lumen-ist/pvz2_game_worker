"""MuMu/PZ 的自动收尾电源动作：正常停游戏、官方关闭实例并验证。"""
from __future__ import annotations

import json
import os
import subprocess
import time

from .winconsole import hidden_creationflags


def stop_game(ctx) -> dict:
    """在ADB仍在线时正常 force-stop 游戏；失败仅报告，不影响已落库奖励。"""
    pkg = ctx.cfg["game"]["package"]
    try:
        ctx.adb.force_stop(pkg)
        return {"ok": True, "package": pkg, "method": "adb am force-stop"}
    except Exception as exc:
        return {"ok": False, "package": pkg, "error": str(exc)}


def shutdown_mumu(cfg: dict, *, log=print, timeout: float = 30.0, runner=subprocess.run) -> dict:
    """用MuMuManager官方 control shutdown 关闭指定实例，绝不 taskkill/关机整台电脑。"""
    mumu = cfg.get("mumu", {})
    manager = mumu.get("manager")
    index = mumu.get("index", 0)
    if not manager or not os.path.isfile(manager):
        return {"ok": False, "error": f"MuMuManager不存在：{manager}"}
    cmd = [manager, "control", "-v", str(index), "shutdown"]
    try:
        out = runner(cmd, cwd=os.path.dirname(manager), capture_output=True, timeout=timeout,
                     creationflags=hidden_creationflags())
    except Exception as exc:
        return {"ok": False, "error": str(exc), "command": cmd}
    stdout = (out.stdout or b"").decode("utf-8", "replace").strip()
    stderr = (out.stderr or b"").decode("utf-8", "replace").strip()
    accepted = out.returncode == 0
    try:
        payload = json.loads(stdout) if stdout else {}
    except Exception:
        payload = {}
    if isinstance(payload, dict) and payload.get("errcode") not in (None, 0):
        accepted = False
    if accepted:
        log("⏻ MuMu官方关闭指令已接受，等待实例退出 ...")
    else:
        log(f"⚠ MuMu关闭未被确认：rc={out.returncode} {stdout[:200]} {stderr[:200]}")
    return {"ok": accepted, "returncode": out.returncode, "response": payload or stdout,
            "error": "" if accepted else (stderr or stdout or "shutdown error")}


def wait_adb_offline(cfg: dict, seconds: float = 18.0) -> bool:
    """只用于UI/报告：等待配置的ADB端点port probe失败；不把等待当硬失败。"""
    import socket
    addr = cfg.get("adb", {}).get("serial", "")
    host, _, port = addr.rpartition(":")
    if not host or not port.isdigit():
        return False
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, int(port)), timeout=0.25):
                pass
        except OSError:
            return True
        time.sleep(0.4)
    return False
