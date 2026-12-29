"""花园事务台环境诊断：发布包首次运行、提 issue 前先执行本脚本。"""

from __future__ import annotations

import importlib
import json
import os
import platform
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from pvz2.login_methods import LOGIN_METHODS, describe_login_methods
from pvz2.mumu_discovery import resolve_mumu_paths
from pvz2.version import __version__


def main() -> int:
    ok = True
    print(f"花园事务台 v{__version__} · 环境诊断")
    print(f"Python {platform.python_version()} · {platform.system()} {platform.release()}")
    if sys.version_info[:2] not in ((3, 12), (3, 13)):
        print(f"  ✗ 需要 64 位 Python 3.12 或 3.13（当前 {platform.python_version()}）")
        ok = False
    else:
        print("  ✓ Python 版本满足要求（3.12/3.13）")
    print("依赖：")
    for module, label in (("numpy", "NumPy"), ("cv2", "OpenCV"), ("PIL", "Pillow")):
        try:
            m = importlib.import_module(module)
            print(f"  ✓ {label} {getattr(m, '__version__', '')}")
        except Exception as exc:
            print(f"  ✗ {label} 未安装或无法导入：{exc}")
            ok = False
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
    resolved = resolve_mumu_paths(cfg)
    print("MuMu：")
    if resolved:
        for key, label in (("manager", "MuMuManager.exe"), ("adb", "adb.exe"), ("main_exe", "MuMuNxMain.exe")):
            value = resolved.get(key, "")
            print(f"  {'✓' if value and os.path.isfile(value) else '·'} {label}: {value or '未找到（通常不影响核心功能）'}")
    else:
        ok = False
        print("  ✗ 未自动找到 MuMuManager.exe")
        print("    1) 确认安装的是 MuMu 模拟器 12（不是旧版 MuMu 6）")
        print("    2) 可设置环境变量 MUMU_HOME=MuMuPlayer 安装目录，例如 ...\\MuMuPlayer")
        print("    3) 或编辑 config.json 的 mumu.manager / adb.path 为实际绝对路径")
    game = cfg.get("game", {})
    print("游戏与登录：")
    print(f"  · 包名：{game.get('package', '—')}")
    login_info = describe_login_methods(cfg)
    print(f"  · config 默认登录方式：{login_info['login_mode'] or '（无效）'}")
    print(f"  · 画面基准：{cfg.get('screen', {}).get('width')}×{cfg.get('screen', {}).get('height')}")
    for method, desc in zip(LOGIN_METHODS, login_info["methods"]):
        tmpl = (cfg.get("templates") or {}).get(method.template_key) or {}
        tmpl_file = ROOT / "assets" / "templates" / str(tmpl.get("file") or "")
        file_ok = bool(tmpl.get("file")) and tmpl_file.is_file()
        usable = desc["available"] and file_ok
        selected = desc["id"] == login_info["login_mode"]
        print(f"    {'✓' if usable else ('✗' if selected else '·')} {desc['label']}（{desc['id']}） · "
              + ("已实机验证" if desc["verified"] else "未完成全链路验证"))
        if not desc["available"]:
            print("      " + str(desc["unavailable_reason"]))
        elif not file_ok:
            print(f"      缺少按钮模板文件：{tmpl_file}")
        if selected and not usable:
            ok = False
    if login_info["error"]:
        print("  ✗ " + login_info["error"])
        ok = False
    print("结论：" + ("环境检查通过，可启动控制台。" if ok else "存在未通过项，请按上面提示处理。"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
