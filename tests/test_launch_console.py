from __future__ import annotations

import importlib.util
import json
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_launcher():
    path = os.path.join(ROOT, "tools", "launch_console.py")
    spec = importlib.util.spec_from_file_location("pvz_launch_console_test_module", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LaunchConsoleLoginTest(unittest.TestCase):
    def setUp(self):
        self.mod = load_launcher()

    def test_default_shortcut_start_does_not_enqueue_game_or_take_over(self):
        args = self.mod.build_parser().parse_args([])
        self.assertFalse(args.open_game)
        # main() 默认只打开控制台，不调用 enqueue_open_game（不会替用户选登录方式）。
        with mock.patch.object(self.mod, "healthy", return_value=True), \
                mock.patch.object(self.mod, "enqueue_open_game") as enqueue, \
                mock.patch.object(self.mod.webbrowser, "open"), \
                mock.patch.object(sys, "argv", ["launch_console.py", "--port", "8765", "--no-browser"]):
            self.assertEqual(self.mod.main(), 0)
        enqueue.assert_not_called()

    def test_explicit_open_game_requires_flag_and_forwards_login_mode(self):
        args = self.mod.build_parser().parse_args(["--open-game", "--login-mode", "official"])
        self.assertTrue(args.open_game)
        self.assertEqual(args.login_mode, "official")
        taptap = self.mod.build_parser().parse_args(["--open-game", "--login-mode", "taptap"])
        self.assertEqual(taptap.login_mode, "taptap")
        with mock.patch.object(self.mod, "healthy", return_value=True), \
                mock.patch.object(self.mod, "enqueue_open_game") as enqueue, \
                mock.patch.object(self.mod.webbrowser, "open"), \
                mock.patch.object(sys, "argv",
                                  ["launch_console.py", "--port", "8765", "--no-browser", "--open-game"]):
            self.assertEqual(self.mod.main(), 0)
        enqueue.assert_called_once_with(8765, "wechat")

    def test_legacy_no_game_still_suppresses_explicit_auto_start(self):
        args = self.mod.build_parser().parse_args(["--open-game", "--no-game"])
        self.assertFalse(args.open_game and not args.no_game)
        with mock.patch.object(self.mod, "healthy", return_value=True), \
                mock.patch.object(self.mod, "enqueue_open_game") as enqueue, \
                mock.patch.object(self.mod.webbrowser, "open"), \
                mock.patch.object(sys, "argv",
                                  ["launch_console.py", "--port", "8765", "--no-browser", "--open-game", "--no-game"]):
            self.assertEqual(self.mod.main(), 0)
        enqueue.assert_not_called()

    def test_explicit_enqueue_sends_runtime_mode_before_open_game(self):
        calls = []

        class Response:
            def __init__(self, payload):
                self.payload = payload

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return json.dumps(self.payload).encode("utf-8")

        def fake_urlopen(request, timeout=0):
            url = request if isinstance(request, str) else request.full_url
            payload = None
            if not isinstance(request, str) and request.data:
                payload = json.loads(request.data.decode("utf-8"))
            calls.append((url, payload))
            if url.endswith("/api/overview"):
                return Response({"active_task": None})
            if url.endswith("/api/system/login-mode"):
                return Response({"ok": True, "login_mode": "taptap"})
            if url.endswith("/api/system/open-game"):
                return Response({"ok": True, "task": {"id": "abc123"}})
            raise AssertionError(url)

        class SaveSink:
            def __init__(self):
                self.text = None

            def __truediv__(self, other):
                return self

            def write_text(self, text, encoding=None):
                self.text = text
                return len(text)

        sink = SaveSink()
        with mock.patch.object(self.mod, "ROOT", sink), \
                mock.patch.object(self.mod.urllib.request, "urlopen", side_effect=fake_urlopen):
            task = self.mod.enqueue_open_game(8765, "taptap")
        saved = json.loads(sink.text)
        self.assertEqual(task, {"id": "abc123"})
        self.assertEqual([url.rsplit("/api/", 1)[-1] for url, _ in calls],
                         ["overview", "system/login-mode", "system/open-game"])
        self.assertEqual(calls[1][1], {"login_mode": "taptap"})
        self.assertEqual(calls[2][1], {"login_mode": "taptap"})
        self.assertEqual((saved["task_id"], saved["login_mode"]), ("abc123", "taptap"))


if __name__ == "__main__":
    unittest.main()
