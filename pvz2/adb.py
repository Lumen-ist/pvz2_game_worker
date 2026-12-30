"""adb 封装：连接、截屏、点击、启动应用。"""

from __future__ import annotations

import re
import subprocess
import time

from .winconsole import hidden_creationflags


class AdbError(RuntimeError):
    pass


class Adb:
    def __init__(self, adb_path: str, serial: str | None = None, default_timeout: int = 30):
        self.adb_path = adb_path
        self.serial = serial
        self.default_timeout = default_timeout

    # ---------- 底层 ----------

    def _cmd(self, args):
        cmd = [self.adb_path]
        if self.serial:
            cmd += ["-s", self.serial]
        return cmd + list(args)

    def run(self, args, timeout: int | None = None):
        return subprocess.run(
            self._cmd(args),
            capture_output=True,
            timeout=timeout or self.default_timeout,
            creationflags=hidden_creationflags(),
        )

    def start_server(self):
        subprocess.run([self.adb_path, "start-server"], capture_output=True, timeout=60,
                       creationflags=hidden_creationflags())

    def connect(self, addr: str) -> str:
        out = self.run(["connect", addr], timeout=30)
        return out.stdout.decode("utf-8", "replace").strip()

    def devices(self) -> dict[str, str]:
        """返回 {serial: state}。"""
        out = self.run(["devices"]).stdout.decode("utf-8", "replace")
        result = {}
        for line in out.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2:
                result[parts[0]] = parts[1]
        return result

    def is_online(self) -> bool:
        if not self.serial:
            return False
        return self.devices().get(self.serial) == "device"

    def shell(self, *args, timeout: int | None = None) -> str:
        out = self.run(["shell", *[str(a) for a in args]], timeout=timeout)
        return out.stdout.decode("utf-8", "replace").strip()

    # ---------- 设备能力 ----------

    def screencap(self) -> bytes:
        out = self.run(["exec-out", "screencap", "-p"], timeout=60)
        if out.returncode != 0 or not out.stdout.startswith(b"\x89PNG"):
            raise AdbError(f"截屏失败: {out.stderr.decode('utf-8', 'replace')[:200]}")
        return out.stdout

    def screencap_raw(self, timeout: float = 4.0) -> bytes:
        """快速读原始RGBA帧：跳过设备端PNG编码和电脑端PNG解码（实测约0.25s vs 0.43s）。"""
        out = self.run(["exec-out", "screencap"], timeout=timeout)
        if out.returncode != 0 or len(out.stdout) < 16:
            raise AdbError(f"原始截屏失败: {out.stderr.decode('utf-8', 'replace')[:200]}")
        return out.stdout

    def tap(self, x, y):
        self.shell("input", "tap", int(x), int(y))

    def keyevent(self, code: int):
        self.shell("input", "keyevent", code)

    def start_activity(self, component: str) -> str:
        return self.shell("am", "start", "-n", component)

    def force_stop(self, package: str) -> str:
        return self.shell("am", "force-stop", package)

    def pidof(self, package: str) -> str:
        # pidof 找不到进程时返回码是 1，这里以输出为准
        return self.shell("pidof", package)

    def current_focus(self) -> str:
        out = self.shell("dumpsys", "window")
        # 焦点值形如 "Window{abc u0 com.popcap.pvz2cthdbk/...}"。
        # MuMu 隐藏/最小化窗口时会额外出现一个 1x1 的虚拟 display(例如 mDisplayId=2)，
        # 它先输出 "mCurrentFocus=null"，真正的 display0 焦点在后面。
        # 不能拿第一个匹配值就认定游戏失焦，否则会把“窗口没显示在电脑上”误报为用户切出。
        values = [m.group(1).strip() for m in re.finditer(r"mCurrentFocus=([^\r\n]+)", out)]
        meaningful = [v for v in values if v and v.lower() not in ("null", "none")]
        if meaningful:
            return meaningful[-1]
        return values[0] if values else ""

    def wm_size(self) -> tuple[int, int] | None:
        out = self.shell("wm", "size")
        m = re.search(r"(\d+)x(\d+)", out)
        if not m:
            return None
        return int(m.group(1)), int(m.group(2))

    def boot_completed(self) -> bool:
        return self.shell("getprop", "sys.boot_completed", timeout=20) == "1"

    def wait_boot(self, timeout: int = 180, interval: float = 0.3) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.is_online() and self.boot_completed():
                return True
            time.sleep(interval)
        return False
