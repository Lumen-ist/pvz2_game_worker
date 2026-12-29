from __future__ import annotations

import os
import unittest
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class WindowsInstallerGuardTest(unittest.TestCase):
    def test_one_click_launcher_never_falls_back_to_bare_system_python(self):
        path = os.path.join(ROOT, "启动花园事务台.bat")
        raw = Path(path).read_bytes()
        self.assertTrue(raw.startswith(b"@echo off"))
        self.assertNotIn("where pythonw", raw.decode("utf-8").lower())
        script = raw.decode("utf-8")
        self.assertIn(r".venv\Scripts\pythonw.exe", script)
        self.assertIn("import numpy, cv2, PIL", script)
        self.assertIn("还没有安装运行依赖", script)
        self.assertIn("运行依赖不完整", script)
        self.assertIn("MessageBox", script)

    def test_setup_rejects_unvalidated_python_and_checks_every_install_stage(self):
        path = os.path.join(ROOT, "setup.ps1")
        raw = Path(path).read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), "Windows PowerShell 5 需要 UTF-8 BOM 才能正确解析中文脚本")
        script = raw.decode("utf-8-sig")
        self.assertIn('@("3.13", "3.12")', script)
        self.assertIn("不受支持", script)
        self.assertIn("是否为受支持的 64 位 3.12/3.13", script)
        self.assertIn("PYTHONIOENCODING", script)
        self.assertIn("Remove-Item -LiteralPath $venvDir -Recurse -Force", script)
        self.assertIn("import numpy, cv2, PIL", script)
        self.assertIn("安装依赖失败", script)
        self.assertIn("创建 .venv 失败", script)

    def test_doctor_reconfigures_stdout_for_non_utf8_windows_console(self):
        path = os.path.join(ROOT, "tools", "doctor.py")
        script = Path(path).read_text(encoding="utf-8")
        self.assertIn('sys.stdout.reconfigure(encoding="utf-8")', script)
        self.assertIn("(3, 12), (3, 13)", script)


if __name__ == "__main__":
    unittest.main()
