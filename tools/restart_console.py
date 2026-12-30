"""更新后的无窗口重启助手：等旧后端退出并释放端口，再用同一 Python 重新拉起启动器。"""
from __future__ import annotations

import ctypes
import socket
import subprocess
import sys
import time
from pathlib import Path


def _alive(pid: int) -> bool:
    if sys.platform != "win32":
        try:
            import os
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x00100000, False, int(pid))  # SYNCHRONIZE
    if not handle:
        return False
    try:
        return kernel.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT
    finally:
        kernel.CloseHandle(handle)


def main() -> int:
    if len(sys.argv) < 4:
        return 2
    old_pid, port, python_exe = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
    deadline = time.time() + 20
    while time.time() < deadline and _alive(old_pid):
        time.sleep(0.2)
    # 端口真正释放后才启动，避免新进程健康检查误连到即将关闭的旧后端。
    while time.time() < deadline:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                break
        time.sleep(0.2)
    root = Path(__file__).resolve().parent.parent
    flags = (getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    subprocess.Popen([python_exe, str(root / "tools" / "launch_console.py"), "--no-browser", "--port", str(port)],
                     cwd=str(root), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=flags, close_fds=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
