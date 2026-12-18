from __future__ import annotations

import json
import os
import subprocess
import types
import unittest
from unittest import mock

from pvz2 import device_power, winconsole
from pvz2.adb import Adb
from pvz2.context import Context


class HiddenConsoleFlagsTest(unittest.TestCase):
    def test_helper_returns_create_no_window_on_windows_and_keeps_extra_flags(self):
        got = winconsole.hidden_creationflags()
        if os.name == "nt":
            self.assertEqual(got, getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
            self.assertTrue(got & 0x08000000)
        else:
            self.assertEqual(got, 0)
        self.assertEqual(winconsole.hidden_creationflags(0x200) & 0x200, 0x200)

    def test_adb_run_and_start_server_hide_every_console_child(self):
        completed = types.SimpleNamespace(returncode=0, stdout=b"ok", stderr=b"")
        adb = Adb("D:/fake/adb.exe", "127.0.0.1:16385")
        with mock.patch("pvz2.adb.subprocess.run", return_value=completed) as run:
            self.assertEqual(adb.shell("echo", "ok").strip(), "ok")
            adb.start_server()
        self.assertEqual(run.call_count, 2)
        first, second = [c.kwargs for c in run.call_args_list]
        for kwargs in (first, second):
            if os.name == "nt":
                self.assertTrue(kwargs["creationflags"] & 0x08000000, "adb console must be hidden")
        self.assertTrue(first["capture_output"])
        self.assertEqual(run.call_args_list[0].args[0], ["D:/fake/adb.exe", "-s", "127.0.0.1:16385", "shell", "echo", "ok"])
        self.assertEqual(run.call_args_list[1].args[0], ["D:/fake/adb.exe", "start-server"])

    def test_mumu_manager_info_launch_polls_use_hidden_console(self):
        ctx = object.__new__(Context)
        ctx.cfg = {"mumu": {"manager": os.path.abspath("tools/fake_mumu_manager.exe"), "index": 0}}
        ctx._mumu_cli_error = ""
        ctx.log = lambda *a, **k: None
        completed = types.SimpleNamespace(returncode=0, stdout=b'{"is_process_started": true}', stderr=b"")
        with mock.patch("pvz2.context.subprocess.run", return_value=completed) as run:
            self.assertEqual(ctx._mumu_cli(["info", "-v", "0"], 7).returncode, 0)
        kw = run.call_args.kwargs
        self.assertEqual(run.call_args.args[0], [ctx.cfg["mumu"]["manager"], "info", "-v", "0"])
        self.assertTrue(kw["capture_output"])
        self.assertEqual(kw["cwd"], os.path.dirname(ctx.cfg["mumu"]["manager"]))
        if os.name == "nt":
            self.assertTrue(kw["creationflags"] & 0x08000000, "MuMuManager console must be hidden")

    def test_mumu_shutdown_uses_hidden_console_and_keeps_json_contract(self):
        seen = {}
        def runner(cmd, **kwargs):
            seen.update(cmd=cmd, **kwargs)
            return types.SimpleNamespace(returncode=0, stdout=json.dumps({"errcode": 0}).encode(), stderr=b"")
        manager = os.path.abspath(__file__)  # 只用于通过“路径存在”前置；runner被替换，不执行Python文件
        got = device_power.shutdown_mumu({"mumu": {"manager": manager, "index": 0}}, runner=runner, log=lambda *a: None)
        self.assertTrue(got["ok"])
        self.assertEqual(seen["cmd"], [manager, "control", "-v", "0", "shutdown"])
        self.assertTrue(seen["capture_output"])
        if os.name == "nt":
            self.assertTrue(seen["creationflags"] & 0x08000000, "MuMu shutdown console must be hidden")


if __name__ == "__main__":
    unittest.main()
