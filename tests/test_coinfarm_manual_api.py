"""人工选卡的请求、任务和探险抢占续跑。使用临时数据库，无 HTTP 监听或设备操作。"""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from pvz2.app import AppService
from pvz2.errors import StepError
from pvz2.framework.registry import FeatureRegistry
from pvz2.framework.store import Store
from pvz2.server import Handler


class ManualLineupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = AppService.__new__(AppService)
        self.app.store = Store(str(Path(tmp.name) / "tasks.db"))
        self.app.config = {"coinfarm": {}, "game": {"package": "test"}}
        self.app.worker = Mock()
        self.app._make_ctx = Mock()
        self.app._make_ctx.return_value.adb.pidof.return_value = "1234"
        self.app.registry = FeatureRegistry()
        self.app._register_features()

    def post(self, **payload):
        handler = Handler.__new__(Handler)
        handler.path = "/api/coinfarm/run"
        handler.server = SimpleNamespace(service=self.app)
        handler._body = lambda: payload
        handler._json = Mock()
        handler.do_POST()
        return handler._json.call_args.args

    def test_run_defaults_to_auto_and_passes_manual_choice(self):
        with patch("pvz2.coinfarm.controller.CoinfarmController") as cls:
            controller = cls.return_value
            controller.run.return_value = {"completed_rounds": 2}
            for options in ({}, {"manual_lineup": False}, {"manual_lineup": True}):
                with self.subTest(options=options):
                    code, body = self.post(rounds=2, **options)
                    self.assertEqual(code, 202)
                    task = self.app.store.get_task(body["task"]["id"])
                    self.assertEqual(task["payload"], {"rounds": 2, **options})
                    self.app._run_coinfarm(task, Mock())
                    if options.get("manual_lineup"):
                        controller.run.assert_called_with(rounds=2, manual_lineup=True, manual_confirmed=False)
                    else:
                        controller.run.assert_called_with(rounds=2)

    def test_invalid_or_forged_flags_rejected_before_touching_device(self):
        for payload in ({"manual_lineup": 1}, {"manual_lineup": "false"}, {"manual_lineup": None},
                        {"manual_lineup": True, "manual_confirmed": True}):
            with self.subTest(payload=payload):
                self.assertEqual(self.post(**payload)[0], 400)
                with self.assertRaises(StepError):
                    self.app._run_coinfarm({"payload": payload}, Mock())
        self.assertEqual(self.post(manual_lineup=True, resume_of="other", manual_confirmed=True)[0], 400)
        self.assertEqual(self.app.store.list_tasks(), [])
        self.app._make_ctx.assert_not_called()

    def test_preemption_carries_confirmation_only_after_in_game_start(self):
        store = self.app.store
        for confirmed in (False, True):
            with self.subTest(confirmed=confirmed):
                self.post(rounds=5, shutdown_after=True, manual_lineup=True)
                tid = store.claim_next_task()["id"]
                store.request_preemption(tid, "探险到期")
                store.set_planner_state(preempted_task_id=tid)
                store.update_task(tid, status="stopped", finished=True, result={
                    "completed_rounds": 2 if confirmed else 0,
                    "lineup": {"manual": True, "confirmed": confirmed},
                })
                self.app._planner_maybe_resume_coinfarm(Mock())
                task = store.claim_next_task()
                self.assertEqual(task["payload"], {
                    "rounds": 3 if confirmed else 5, "resume_of": tid, "shutdown_after": True,
                    "manual_lineup": True, "manual_confirmed": confirmed,
                })
                with patch("pvz2.coinfarm.controller.CoinfarmController") as cls:
                    cls.return_value.run.return_value = {"completed_rounds": 0, "stopped_by_user": True}
                    self.app._run_coinfarm(task, Mock())
                    cls.return_value.run.assert_called_once_with(
                        rounds=3 if confirmed else 5, manual_lineup=True, manual_confirmed=confirmed,
                    )
                store.update_task(task["id"], status="stopped", finished=True)

    def test_user_stop_never_resumes_even_when_adventure_is_due(self):
        store = self.app.store
        self.post(rounds=0, manual_lineup=True)
        tid = store.claim_next_task()["id"]
        store.cancel_task(tid)
        self.assertFalse(store.request_preemption(tid, "稍晚到达的调度请求")["ok"])
        store.set_planner_state(next_wake_at="2020-01-01T00:00:00+00:00")
        plan = {"id": "test", "status": "active", "settings": {}}
        with patch.object(store, "current_adventure_plan", return_value=plan):
            self.app._adventure_planner_tick()
        self.assertFalse(store.is_preempt_requested(tid))
        store.update_task(tid, status="stopped", finished=True, result={"completed_rounds": 1})
        store.set_planner_state(preempted_task_id=tid)
        self.app._planner_maybe_resume_coinfarm(Mock())
        self.assertIsNone(store.claim_next_task())
