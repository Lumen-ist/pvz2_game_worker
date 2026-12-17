"""计划激活期间阻止Windows空闲睡眠；关显示器无影响，不改变全局电源计划。"""
from __future__ import annotations

import ctypes
import os
import threading

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


class SleepGuard:
    def __init__(self, log=print):
        self.log = log
        self.active = False
        self._lock = threading.Lock()

    def acquire(self) -> bool:
        if os.name != "nt":
            return False
        with self._lock:
            if self.active:
                return True
            try:
                ok = ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
                if ok:
                    self.active = True
                    self.log("🔌 探险计划运行中：已请求Windows空闲时不睡眠（允许关显示器，不保证合盖不休眠）")
                return bool(ok)
            except Exception as exc:
                self.log(f"⚠ 无法设置空闲防睡眠（不影响计划执行）：{exc}")
                return False

    def release(self) -> None:
        if os.name != "nt" or not self.active:
            return
        with self._lock:
            if self.active:
                try:
                    ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
                finally:
                    self.active = False
                    self.log("🔌 探险计划当前无需等待：已释放Windows空闲防睡眠")
