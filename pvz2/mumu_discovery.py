"""让发布包能在不同 MuMu 模拟器 12 安装位置上自动找到管理器和 ADB。

查找顺序：环境变量 → 配置中明确且存在的路径 → Windows 卸载注册表 →
常见安装位置 → PATH。只在调用方传入的配置字典上就地补全，不写回文件，
也不修改用户原来的其他配置。
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

try:  # 非 Windows 开发机也能导入本模块，便于跑离线单元测试。
    import winreg  # type: ignore
except ImportError:  # pragma: no cover - 非 Windows
    winreg = None  # type: ignore


def _is_manager(path: Path | None) -> bool:
    try:
        return bool(path and path.is_file() and path.name.lower() == "mumumanager.exe")
    except OSError:
        return False


def _near(path: Path | str | None) -> Path | None:
    """在给定路径本身/父目录附近探测常见的 MuMuManager 相对位置。"""
    if not path:
        return None
    try:
        raw = Path(os.path.expandvars(str(path).strip().strip('"')))
    except (OSError, ValueError):
        return None
    bases = []
    if raw.suffix.lower() == ".exe" or raw.is_file():
        bases.append(raw.parent)
        bases.extend(list(raw.parents)[:3])
    else:
        bases.append(raw)
        bases.extend(list(raw.parents)[:2])
    relatives = (
        "MuMuManager.exe", "nx_main/MuMuManager.exe", "shell/MuMuManager.exe",
        "MuMuPlayer/nx_main/MuMuManager.exe", "MuMuPlayer/shell/MuMuManager.exe",
        "MuMuPlayer-12.0/shell/MuMuManager.exe", "MuMuPlayer-12.0/nx_main/MuMuManager.exe",
    )
    for base in bases:
        for rel in relatives:
            candidate = base / rel
            if _is_manager(candidate):
                return candidate
    # 注册表 DisplayIcon 指向 nx_main\MumuNxMain.ico；同目录已有 MuMuManager.exe。
    if raw.is_file() and raw.exists():
        candidate = raw.parent / "MuMuManager.exe"
        if _is_manager(candidate):
            return candidate
    return None


def _env_candidates():
    direct = os.environ.get("MUMU_MANAGER", "").strip()
    if direct:
        found = _near(direct)
        if found:
            yield found
    for name in ("MUMU_HOME", "MUMU_PLAYER_HOME"):
        home = os.environ.get(name, "").strip()
        if home:
            found = _near(home)
            if found:
                yield found


def _registry_candidates():
    if winreg is None:
        return
    uninstall = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_READ, getattr(winreg, "KEY_WOW64_32KEY", winreg.KEY_READ)):
            try:
                root = winreg.OpenKey(hive, uninstall, 0, view)
            except OSError:
                continue
            try:
                count = winreg.QueryInfoKey(root)[0]
                for i in range(count):
                    try:
                        sub = winreg.EnumKey(root, i)
                        with winreg.OpenKey(root, sub) as key:
                            values = {}
                            for field in ("DisplayName", "Publisher", "InstallLocation", "DisplayIcon", "UninstallString"):
                                try:
                                    values[field], _ = winreg.QueryValueEx(key, field)
                                except OSError:
                                    values[field] = ""
                    except OSError:
                        continue
                    blob = " ".join(str(v or "") for v in values.values()).lower()
                    if "mumu" not in blob and "网易" not in blob:
                        continue
                    for field in ("InstallLocation", "DisplayIcon", "UninstallString"):
                        raw = str(values.get(field) or "").strip()
                        if not raw:
                            continue
                        raw = raw.split(",")[0].strip().strip('"')
                        found = _near(raw)
                        if found:
                            yield found
            except OSError:
                continue
            finally:
                try:
                    winreg.CloseKey(root)
                except OSError:
                    pass


def _common_candidates():
    roots = []
    for env in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA", "ProgramData"):
        val = os.environ.get(env)
        if val:
            roots.extend([Path(val), Path(val) / "Programs"])
    for drive in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        base = Path(f"{drive}:\\")
        try:
            if not base.exists():
                continue
        except OSError:
            continue
        roots.extend([
            base / "Program Files" / "Netease", base / "Program Files (x86)" / "Netease",
            base / "Program Files" / "MuMu", base / "Games",
        ])
    for root in roots:
        for rel in (
            "Netease/MuMuPlayer-12.0", "Netease/MuMuPlayerGlobal-12.0",
            "MuMuPlayer-12.0", "MuMuPlayer", "mumu模拟器/MuMuPlayer",
            "MuMuPlayer/nx_main", "MuMuPlayer-12.0/shell",
        ):
            found = _near(root / rel)
            if found:
                yield found
    which = shutil.which("MuMuManager.exe")
    if which:
        found = _near(which)
        if found:
            yield found


def discover_mumu_manager() -> Path | None:
    """返回本机可用的 MuMuManager.exe；找不到时返回 None。"""
    for group in (_env_candidates, _registry_candidates, _common_candidates):
        try:
            for found in group():
                if _is_manager(found):
                    return found
        except OSError:
            continue
    return None


def _adb_near(manager: Path) -> Path | None:
    roots = [manager.parent]
    if manager.parent.name.lower() in ("nx_main", "shell"):
        roots.append(manager.parent.parent)
    direct = [manager.parent / "adb.exe", manager.parent.parent / "adb.exe"]
    for candidate in direct:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            pass
    for root in roots:
        try:
            patterns = ("adb.exe", "shell/adb.exe", "nx_main/adb.exe", "nx_device/*/shell/adb.exe")
            for pattern in patterns:
                for candidate in sorted(root.glob(pattern)):
                    if candidate.is_file():
                        return candidate
        except OSError:
            continue
    return None


def resolve_mumu_paths(cfg: dict, *, discover=None) -> dict | None:
    """补全 cfg 的 manager/adb/main_exe 路径；返回解析结果或 None。

    ``discover`` 只供测试注入假发现器。只有路径不存在/为 auto 时才搜索，
    因此用户想覆盖为自定义目录时仍可直接在 config.json 写绝对路径。
    """
    mumu = cfg.setdefault("mumu", {})
    adb = cfg.setdefault("adb", {})
    configured = str(mumu.get("manager") or "").strip()
    manager = None
    if configured and configured.lower() != "auto":
        manager = _near(configured)
    if manager is None:
        found = (discover or discover_mumu_manager)()
        manager = _near(found) if found else None
    if manager is None:
        return None
    mumu["manager"] = str(manager)
    main = manager.with_name("MuMuNxMain.exe")
    if main.is_file():
        mumu["main_exe"] = str(main)
    adb_path = _adb_near(manager)
    configured_adb = str(adb.get("path") or "").strip()
    if adb_path is not None and (not configured_adb or configured_adb.lower() == "auto" or not Path(configured_adb).is_file()):
        adb["path"] = str(adb_path)
    if not adb.get("serial"):
        adb["serial"] = "127.0.0.1:16384"
    return {"manager": str(manager), "adb": str(adb.get("path") or ""), "main_exe": mumu.get("main_exe", "")}
