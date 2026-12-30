"""运行上下文：设备、识别、点击守卫、截图留证，全都挂在这里。

所有模块只依赖 Context，不直接碰 adb 或文件系统。
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time

from .adb import Adb, AdbError
from .errors import StepError
from .mumu_discovery import resolve_mumu_paths
from .vision import Matcher, png_bytes_to_rgb, raw_screencap_to_rgb, rgb_to_gray
from .winconsole import hidden_creationflags

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Context:
    def __init__(self, cfg: dict, log=print, dry_run: bool = False):
        self.cfg = cfg
        self.log = log
        self.dry_run = dry_run
        # 发布版 config.json 使用 auto；这里只在本机运行时找到实际路径并写回内存。
        resolve_mumu_paths(cfg)
        self.adb = Adb(cfg["adb"]["path"], cfg["adb"]["serial"])
        self.matcher = Matcher(
            os.path.join(ROOT, "assets", "templates"), cfg["templates"]
        )
        self.threshold = cfg["thresholds"]["match"]
        self.timing = cfg["timing"]
        self.coords = cfg["coords"]
        self.blocklist = cfg.get("safety", {}).get("blocklist", [])

        self.clicks = 0
        self.refusals: list[str] = []

        self._raw: bytes | None = None
        self._rgb = None
        self._gray = None
        self._t = 0.0

    # ------------------------------------------------------------ 设备准备

    @staticmethod
    def _rc_hex(code: int) -> str:
        return f"0x{code & 0xFFFFFFFF:08X}"

    def _mumu_cli(self, args: list[str], timeout: float):
        """在安装目录调用 CLI；保留退出码，管理器崩溃时绝不假装已发出开机。"""
        manager = self.cfg["mumu"]["manager"]
        try:
            return subprocess.run(
                [manager, *args], cwd=os.path.dirname(manager), capture_output=True, timeout=timeout,
                creationflags=hidden_creationflags(),
            )
        except subprocess.TimeoutExpired:
            self._mumu_cli_error = f"MuMuManager {args[0]} 超过 {timeout:g}s 未返回"
            self.log("  ⚠ " + self._mumu_cli_error)
        except OSError as exc:
            self._mumu_cli_error = f"MuMuManager 无法执行：{exc}"
            self.log("  ⚠ " + self._mumu_cli_error)
        return None

    def mumu_info(self) -> dict:
        index = self.cfg["mumu"]["index"]
        out = self._mumu_cli(
            ["info", "-v", str(index)], float(self.cfg["mumu"].get("manager_timeout_seconds", 7))
        )
        if out is None:
            return {}
        if out.returncode != 0:
            self._mumu_cli_error = f"MuMuManager info 异常退出 {self._rc_hex(out.returncode)}"
            self.log("  ⚠ " + self._mumu_cli_error + "（将尝试兼容启动入口）")
            return {}
        try:
            data = json.loads(out.stdout.decode("utf-8", "replace") or "{}")
            return data if isinstance(data, dict) else {}
        except Exception as exc:
            self._mumu_cli_error = f"MuMuManager info 输出无法解析：{exc}"
            self.log("  ⚠ " + self._mumu_cli_error)
            return {}

    def launch_instance(self) -> bool:
        index = self.cfg["mumu"]["index"]
        out = self._mumu_cli(
            ["control", "-v", str(index), "launch"],
            float(self.cfg["mumu"].get("manager_timeout_seconds", 7)),
        )
        if out is None:
            return False
        if out.returncode != 0:
            self._mumu_cli_error = f"MuMuManager launch 异常退出 {self._rc_hex(out.returncode)}"
            self.log("  ⚠ " + self._mumu_cli_error)
            return False
        self.log("  MuMuManager: launch 已接受")
        return True

    def _launch_gui_fallback(self):
        """管理器不兼容时的后备：使用官方桌面快捷方式同一入口 MuMuNxMain --from-shortcut。"""
        manager = self.cfg["mumu"]["manager"]
        main = self.cfg["mumu"].get("main_exe") or os.path.join(os.path.dirname(manager), "MuMuNxMain.exe")
        if not os.path.isfile(main):
            return None
        flags = 0
        if os.name == "nt":
            flags = getattr(subprocess, "DETACHED_PROCESS", 0x8) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
        try:
            proc = subprocess.Popen(
                [main, "--from-shortcut"], cwd=os.path.dirname(main), stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True,
            )
        except OSError as exc:
            self.log(f"  ⚠ MuMu GUI 后备入口无法执行：{exc}")
            return None
        self.log("  MuMuManager 不可用，已尝试官方 GUI 后备入口")
        return proc

    def _adb_tcp_reachable(self) -> bool:
        addr = self.cfg["adb"]["serial"]
        host, _, port = addr.rpartition(":")
        if not host or not port.isdigit():
            return False
        try:
            with socket.create_connection((host, int(port)), timeout=0.25):
                return True
        except OSError:
            return False

    def _adopt_mumu_adb_port(self, info: dict):
        """MuMu 的 ADB 端口会随重启/残留实例变化，以管理器当前上报为准。"""
        port = info.get("adb_port") if isinstance(info, dict) else None
        if isinstance(port, bool) or not isinstance(port, (int, str)):
            return self.cfg["adb"]["serial"]
        try:
            port_int = int(port)
        except (TypeError, ValueError):
            return self.cfg["adb"]["serial"]
        if not 1 <= port_int <= 65535:
            return self.cfg["adb"]["serial"]
        host = info.get("adb_host_ip") or "127.0.0.1"
        addr = f"{host}:{port_int}"
        if addr != self.cfg["adb"]["serial"] or addr != getattr(self.adb, "serial", None):
            self.log(f"  MuMuManager 当前 ADB 地址：{addr}（自动采用，不写死旧端口）")
            self.adb.serial = addr
            self.cfg["adb"]["serial"] = addr
        return addr

    @staticmethod
    def _mumu_headless_only(info: dict) -> bool:
        """管理器明确说可见进程未启动，但ADB/VM仍活着：这是关闭窗口后的Headless残留。"""
        return bool(info) and (info.get("is_process_started") is False or info.get("is_android_started") is False)

    def ensure_device(self):
        started = time.monotonic()
        if getattr(self, "_device_ready", False) and self.adb.is_online():
            return
        self.adb.start_server()
        self._mumu_cli_error = ""
        info = self.mumu_info()
        addr = self._adopt_mumu_adb_port(info)
        headless_only = self._mumu_headless_only(info)
        if headless_only:
            self.log("检测到ADB/后台虚拟机仍在线，但MuMu可见窗口进程已不在（窗口被关闭后的Headless残留）；"
                     "不能当作已恢复，准备重新拉起可见实例 ...")
        elif self.adb.is_online() and self.adb.boot_completed():
            self.log("模拟器已在线")
            self._device_ready = True
            self.device_startup = {"mode": "already_online", "seconds": round(time.monotonic() - started, 2)}
            self._verify_ready_resolution()
            return
        # ADB daemon 刚重启或MuMu换了ADB端口：先探测当前管理器上报端口并重连。
        attached = False if headless_only else self.adb.is_online()
        if not attached and not headless_only and self._adb_tcp_reachable():
            self.adb.connect(addr)
            attached = self.adb.is_online()
        if attached:
            self.log(f"模拟器已运行，ADB已连接 {addr}，等待系统引导 ...")
        elif not headless_only:
            self.log("模拟器未就绪，准备开机 ...")
        launched_process = None
        launched = False
        if not attached and (headless_only or not info or not info.get("is_android_started")):
            launched = self.launch_instance()
            if not launched:
                launched_process = self._launch_gui_fallback()
        # 低延迟探测端口：管理器崩溃也能快速报错。
        deadline = time.monotonic() + float(self.timing["boot_timeout"])
        probe_deadline = time.monotonic() + float(self.cfg["mumu"].get("launch_probe_timeout_seconds", 90))
        grace = float(self.cfg["mumu"].get("launch_failure_grace_seconds", 3))
        wait_started = time.monotonic()
        connected = attached
        require_new_visible = bool(headless_only and (launched or launched_process is not None))
        last_info_poll = 0.0
        restart_attempted = False
        restart_accepted = False
        offline_recovery_after = float(self.cfg["mumu"].get("offline_restart_after_seconds", 30))
        while time.monotonic() < min(deadline, probe_deadline):
            now = time.monotonic()
            if require_new_visible:
                # 旧Headless在重启过渡期可能仍回应ADB，必须等管理器确认新可见实例已启动并采用新端口。
                if now - last_info_poll >= 0.45:
                    last_info_poll = now
                    fresh = self.mumu_info()
                    if fresh and fresh.get("is_process_started") and fresh.get("is_android_started"):
                        addr = self._adopt_mumu_adb_port(fresh)
                        require_new_visible = False
                        connected = False
                        info = fresh
                        self.log(f"管理器确认可见实例已重新启动，当前ADB地址 {addr}")
                if require_new_visible:
                    if launched_process is not None and launched_process.poll() is not None and now - wait_started >= grace:
                        code = launched_process.returncode
                        raise StepError(
                            f"MuMu可见窗口恢复失败：管理器异常（{self._mumu_cli_error or '无输出'}），"
                            f"GUI后备入口退出码 {self._rc_hex(code)}。已快速停止，未盲等。"
                        )
                    time.sleep(0.3)
                    continue
            if self._adb_tcp_reachable():
                if not connected:
                    self.adb.connect(addr)
                    if self.adb.is_online():
                        connected = True
                        self.log(f"  adb 已连接 {addr}（端口探测 {time.monotonic() - wait_started:.1f}s）")
                if connected and self.adb.boot_completed():
                    self.log(f"Android 已启动（设备就绪共 {time.monotonic() - started:.1f}s）")
                    self._device_ready = True
                    if headless_only:
                        mode = "restarted_visible_from_headless"
                    elif attached:
                        mode = "already_running_attached"
                    elif launched:
                        mode = "started_by_system"
                    else:
                        mode = "gui_fallback"
                    self.device_startup = {
                        "mode": mode,
                        "called_launcher": launched or launched_process is not None,
                        "adb_serial": addr, "visible_restart": headless_only,
                        "offline_recovery_restart": restart_accepted,
                        "seconds": round(time.monotonic() - started, 2),
                    }
                    self._verify_ready_resolution()
                    return
                # 2026-12-19实机：MuMuManager已报可见实例/Android started，端口也开着，
                # 但adb一直offline；盲等会卡满180秒且OpenGame根本不会被执行。
                # 给正常冷启动留30秒；若管理器确认已运行却仍离线，官方restart仅恢复一次，
                # 随后继续正常连接/引导/分辨率校验，不直接跳过等待。
                manager_claims_started = bool(info and info.get("is_process_started") and info.get("is_android_started"))
                if (not connected and not require_new_visible and manager_claims_started
                        and not restart_attempted and now - wait_started >= offline_recovery_after):
                    restart_attempted = True
                    self.log(f"  ⚠ MuMu管理器已显示启动，但ADB持续约{now - wait_started:.0f}s处于offline；"
                             "调用官方 control restart 恢复一次（非强杀） ...")
                    rr = self._mumu_cli(["control", "-v", str(self.cfg["mumu"].get("index", 0)), "restart"],
                                        timeout=max(10.0, float(self.cfg["mumu"].get("manager_timeout_seconds", 7))))
                    restart_accepted = bool(rr is not None and rr.returncode == 0)
                    info = {}
                    connected = False
                    if restart_accepted:
                        self.log("  ↻ MuMu官方restart已接受，重新等待ADB上线与Android引导 ...")
                    else:
                        self.log("  ⚠ MuMu官方restart未接受，将继续原有有限等待（不无限重启）")
            else:
                if launched_process is not None and launched_process.poll() is not None:
                    code = launched_process.returncode
                    if now - wait_started >= grace:
                        raise StepError(
                            f"MuMu启动失败：管理器异常（{self._mumu_cli_error or '无输出'}），"
                            f"GUI后备入口退出码 {self._rc_hex(code)}，ADB端口未打开。已快速停止，未继续盲等。"
                        )
                elif not attached and not launched and launched_process is None and now - wait_started >= grace:
                    raise StepError(
                        f"MuMu启动失败：{self._mumu_cli_error or '管理器无响应，且无可用GUI后备入口'}；已快速停止，未继续盲等。"
                    )
            time.sleep(0.3)
        if not self._adb_tcp_reachable():
            detail = self._mumu_cli_error or "启动入口未打开ADB端口"
            raise StepError(f"MuMu启动超时：{detail}（已快查 {time.monotonic() - wait_started:.1f}s，不再长时间盲等）")
        remaining = max(0.1, deadline - time.monotonic())
        if not self.adb.wait_boot(remaining, interval=0.3):
            raise StepError("模拟器启动超时（Android 未完成引导）")
        self._device_ready = True
        self.device_startup = {"mode": "restarted_visible_from_headless" if headless_only else
                              ("already_running_attached" if attached else ("started_by_system" if launched else "gui_fallback")),
                               "adb_serial": addr, "visible_restart": headless_only,
                               "offline_recovery_restart": restart_accepted,
                               "seconds": round(time.monotonic() - started, 2)}
        self._verify_ready_resolution()

    def _verify_ready_resolution(self):
        # 启动即校验分辨率：所有坐标和模板都依赖 1920x1080，
        # 不符就立刻报错退出，绝不带着错位的坐标去点。
        gray = self.frame(force=True)
        h, w = gray.shape
        expect = self.cfg["screen"]
        if (w, h) != (expect["width"], expect["height"]):
            # 游戏被强制停止后，MuMu 可能停在竖屏桌面/TapTap 详情页。
            # 此时游戏还没启动（由 open_game 负责），不能把桌面的竖屏
            # 误当成游戏分辨率错误。游戏进程存在时仍在这里严格拦截。
            pkg = self.cfg["game"]["package"]
            if not self.adb.pidof(pkg):
                self.log(
                    f"当前画面 {w}x{h}（游戏未运行，多为模拟器竖屏桌面）；"
                    "先启动游戏，横屏后再校验分辨率"
                )
                return
        self.check_resolution(gray)
        self.log(f"分辨率校验通过：{gray.shape[1]}x{gray.shape[0]}")

    def check_resolution(self, gray):
        expect = self.cfg["screen"]
        h, w = gray.shape
        if (w, h) != (expect["width"], expect["height"]):
            raise StepError(
                f"画面 {w}x{h} 与配置 {expect['width']}x{expect['height']} 不符，"
                "请把模拟器分辨率固定为 1920x1080"
            )

    # ------------------------------------------------------------ 截屏

    def capture(self):
        try:
            rgb = raw_screencap_to_rgb(self.adb.screencap_raw())
        except (AttributeError, OSError, ValueError, AdbError, subprocess.TimeoutExpired):
            # 兼容非Android12/模拟器返回差异：只在快速路径不可用时才走PNG。
            raw = self.adb.screencap()
            rgb = png_bytes_to_rgb(raw)
            return raw, rgb, rgb_to_gray(rgb)
        return None, rgb, rgb_to_gray(rgb)

    def frame(self, force: bool = False):
        """取当前画面灰度图，0.4s 内复用缓存。"""
        now = time.monotonic()
        if force or self._gray is None or now - self._t > 0.4:
            self._raw, self._rgb, self._gray = self.capture()
            # 缓存从截屏完成起算。慢设备上 capture 自身可能超过 0.4s，
            # 后续 rgb() 仍应返回刚校验过分辨率的同一帧。
            self._t = time.monotonic()
        return self._gray

    def rgb(self):
        self.frame()
        return self._rgb

    def save_shot(self, tag: str) -> str:
        folder = os.path.join(ROOT, "logs", "shots")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"{time.strftime('%Y%m%d_%H%M%S')}_{tag}.png")
        with open(path, "wb") as f:
            f.write(self._raw or self.adb.screencap())
        return path

    # ------------------------------------------------------------ 识别

    def find(self, name: str):
        return self.matcher.match(self.frame(), name)

    def find_ok(self, name: str) -> bool:
        return self.find(name)[0] >= self.threshold

    def close_controls(self):
        """通用弹窗关闭控件（暖橙圆底 + 奶黄 X），返回按可信度排序的列表。"""
        from .popups import find_close_controls

        return find_close_controls(self.rgb())

    def wait_for(self, name: str, timeout: float = 4.0, interval: float = 0.5) -> bool:
        """等某个图案出现（界面有动画/加载延迟时用）。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.find_ok(name):
                return True
            time.sleep(interval)
        return False

    # ------------------------------------------------------------ 点击守卫

    def tap_xy(self, x: float, y: float, why: str, check_guard: bool = True) -> bool:
        x, y = int(x), int(y)
        for item in (self.blocklist if check_guard else []):
            x0, y0, x1, y1 = item["rect"]
            if not (x0 <= x <= x1 and y0 <= y <= y1):
                continue
            # when：只在指定界面出现时才生效，避免误伤其他面板的同位置元素
            when = item.get("when")
            if when and not self.find_ok(when):
                continue
            # unless：该界面出现时豁免（例如领奖弹窗在场时，底部的【完成探险】
            # 会落在小区旁边的坐标上，不能被误拦）
            unless = item.get("unless")
            if unless and self.find_ok(unless):
                continue
            self.refusals.append(item["name"])
            self.log(f"  ⛔ 拒绝点击 {why} @({x},{y})：命中黑名单「{item['name']}」")
            return False
        if self.dry_run:
            self.log(f"  [dry-run] 本应点击 {why} @({x},{y})")
            return False
        self.log(f"  点击 {why} @({x},{y})")
        self.adb.tap(x, y)
        self.clicks += 1
        self._gray = None
        return True

    def tap_key(self, key: str, why: str) -> bool:
        x, y = self.coords[key]
        return self.tap_xy(x, y, why)

    def tap_template(self, name: str, why: str) -> bool:
        """按模板命中位置点击——适用于位置会变、或盲点容易误触的按钮。"""
        score, center = self.find(name)
        if score < self.threshold or center is None:
            self.log(f"  ⚠ 未找到目标图案 {name}（score={score:.2f}），跳过：{why}")
            return False
        return self.tap_xy(center[0], center[1], why, check_guard=False)

    # ------------------------------------------------------------ 导航

    def close_panel(self, attempt: int = 0) -> bool:
        """关掉当前功能面板：**优先用模板认准 ×**，最后才用返回键。

        之前靠固定坐标 + 返回键兜底，结果 BACK 触发了安卓的
        "确认退出吗"系统弹窗，非常危险。现在：
          1) 已知面板的 × 模板（位置和尺寸各不同，所以分面板登记）
          2) 通用弹窗 ×
          3) 空白处（【竞技】面板只吃这一招）
          4) 返回键（最后手段）
        """
        generic = self.close_controls()
        if generic:
            c = generic[0]
            return self.tap_xy(c.x, c.y, "点击金色 × 关闭面板")

        for tpl in ("adv_close_x", "friend_close_x", "popup_x"):
            if self.find_ok(tpl):
                return self.tap_template(tpl, "点击 × 关闭面板")

        # 【竞技】面板没有自己的 ×，点面板外的空白处才收起。
        # 不能走下面的通用关闭点——那三个点都压在主界面的活动图标上
        # （聚宝盆 / 抽大奖 / 天天福利），会顺手把活动点开。
        if self.find_ok("arena_anchor"):
            point = self.coords["empty_spot"]
            if self.dry_run:
                self.log(f"  [dry-run] 本应点击空白处 {point} 收起【竞技】面板")
                return False
            self.log(f"  点击空白处 {point} 收起【竞技】面板")
            self.adb.tap(point[0], point[1])
            self.clicks += 1
            self._gray = None
            return True

        closes = self.coords.get("panel_closes", [])
        options = [("panel_close", p) for p in closes]
        options.append(("empty_spot", self.coords["empty_spot"]))
        options.append(("back", None))

        kind, point = options[attempt % len(options)]
        if kind == "back":
            self.log("  （兜底）按返回键尝试关闭面板")
            if not self.dry_run:
                self.adb.keyevent(4)
            return True
        if self.dry_run:
            self.log(f"  [dry-run] 本应点击 {point} 关闭面板")
            return False
        self.log(f"  点击 {point} 尝试关闭面板")
        self.adb.tap(point[0], point[1])
        self.clicks += 1
        self._gray = None
        return True

    def go_home(self, tries: int = 8) -> bool:
        """尽量回到主界面：先关弹窗，再关面板，最后按返回键。"""
        from .states import classify

        for i in range(tries):
            gray = self.frame(force=True)
            state, _score = classify(self.matcher, gray, self.threshold, rgb=self.rgb())
            if state == "home":
                return True
            if state.startswith("popup"):
                from .popups import dismiss

                if dismiss(self, "弹窗"):
                    continue
            if state == "panel":
                self.close_panel(i)
                time.sleep(1.2)
                continue
            if self.dry_run:
                return False
            self.log("  按返回键回退")
            self.adb.keyevent(4)
            time.sleep(self.timing["action_wait"])
        gray = self.frame(force=True)
        state, _ = classify(self.matcher, gray, self.threshold, rgb=self.rgb())
        return state == "home"
