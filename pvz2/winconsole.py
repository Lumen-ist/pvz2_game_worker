"""Windows 运行期控制台子进程的隐藏标志。

后台服务用 pythonw.exe 启动时没有控制台。此时每启动一个 console-subsystem
程序（adb.exe / MuMuManager.exe），Windows 会为该子进程新建并闪一下控制台窗口；
capture_output 并不能阻止窗口创建。CREATE_NO_WINDOW 才是隐藏它的正确方式。

只用于短命的后台命令行子进程；需要显示自己GUI窗口的 MuMuNxMain 启动不走这里。
"""
from __future__ import annotations

import os
import subprocess


def hidden_creationflags(extra: int = 0) -> int:
    """返回隐藏控制台的 creationflags；非Windows为0，可安全传给subprocess。"""
    flags = int(extra)
    if os.name == "nt":
        flags |= int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    return flags
