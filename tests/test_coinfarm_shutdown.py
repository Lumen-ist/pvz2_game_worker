from __future__ import annotations

import copy
import os
import shutil
import types
import unittest
import uuid
from unittest import mock

from pvz2.app import AppService
from pvz2.framework.runtime import TaskRuntime


class CoinfarmShutdownOptionTest(unittest.TestCase):
    def setUp(self):
        base = os.path.join(os.path.dirname(__file__), ".tmp")
        os.makedirs(base, exist_ok=True)
        self.root = os.path.join(base, "cf-shutdown-" + uuid.uuid4().hex)
        os.makedirs(self.root)
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))
        self.svc = AppService(db_path=os.path.join(self.root, "t.db"), start_worker=False, logger=lambda m: None)
        self.addCleanup(self.svc.close)
        self.store = self.svc.store
        self.svc._make_ctx = lambda rt: types.SimpleNamespace(ensure_device=lambda: None)

    def run_fake(self, payload, outcome, *, preempt=False, shutdown_ok=True):
        task = self.store.create_task("coinfarm", "run", payload)
        if preempt:
            task = self.store.claim_next_task()
            self.store.request_preemption(task["id"], "模拟探险到期抢占")
        rt = TaskRuntime(self.store, task, logger=lambda m: None)
        result = {"rounds": [], "coin_balance_before": 1000, "coin_balance_after": 2000, "coins_gained": 1000}
        result.update(outcome)
        class FakeController:
            def __init__(self, ctx, cfg, **kwargs):
                self.kwargs = kwargs
            def run(self, rounds):
                return copy.deepcopy(result)
        stop_mock = mock.Mock(return_value={"ok": True, "package": "pkg"})
        power_mock = mock.Mock(return_value={"ok": shutdown_ok, "error": "" if shutdown_ok else "simulated reject"})
        with mock.patch("pvz2.coinfarm.controller.CoinfarmController", FakeController), \
                mock.patch("pvz2.device_power.stop_game", stop_mock), \
                mock.patch("pvz2.device_power.shutdown_mumu", power_mock):
            got = self.svc._run_coinfarm(task, rt)
        return got, stop_mock, power_mock

    def test_requested_finite_rounds_complete_closes_game_then_mumu_and_persists(self):
        got, stop, power = self.run_fake({"rounds": 80, "shutdown_after": True},
                                        {"completed_rounds": 80, "stopped_by_user": False})
        self.assertEqual((stop.call_count, power.call_count), (1, 1))
        self.assertTrue(got["auto_shutdown"]["requested"])
        self.assertTrue(got["auto_shutdown"]["attempted"])
        self.assertTrue(got["auto_shutdown"]["ok"])
        latest = self.store.latest_coinfarm_run()
        self.assertEqual((latest["status"], latest["rounds_completed"]), ("completed", 80))
        self.assertTrue(latest["data"]["shutdown_after"])
        self.assertTrue(latest["data"]["auto_shutdown"]["ok"])
        self.assertEqual(latest["data"]["auto_shutdown"]["mumu_shutdown"]["ok"], True)

    def test_default_without_option_never_closes_device(self):
        got, stop, power = self.run_fake({"rounds": 80}, {"completed_rounds": 80, "stopped_by_user": False})
        self.assertEqual((stop.call_count, power.call_count), (0, 0))
        self.assertEqual(got["auto_shutdown"], {"requested": False, "attempted": False})

    def test_cancelled_before_requested_rounds_does_not_power_off(self):
        got, stop, power = self.run_fake({"rounds": 80, "shutdown_after": True},
                                        {"completed_rounds": 11, "stopped_by_user": True})
        self.assertEqual((stop.call_count, power.call_count), (0, 0))
        self.assertTrue(got["auto_shutdown"]["skipped"])
        self.assertEqual(got["auto_shutdown"]["reason"], "stopped_before_requested_rounds")
        self.assertEqual(self.store.latest_coinfarm_run()["status"], "stopped")

    def test_planner_preemption_never_powers_off_and_resume_segment_inherits_option(self):
        got, stop, power = self.run_fake({"rounds": 80, "shutdown_after": True},
                                        {"completed_rounds": 18, "stopped_by_user": True}, preempt=True)
        self.assertEqual((stop.call_count, power.call_count), (0, 0))
        self.assertEqual(got["auto_shutdown"]["reason"], "preempted_by_adventure_planner")
        self.assertEqual(self.store.latest_coinfarm_run()["status"], "paused_for_adventure")
        # 续跑剩余62轮：继承“全部完成再关机”的选择，不能在续跑末段丢掉。
        orig = self.store.latest_coinfarm_run()
        task = self.store.get_task(orig["task_id"])
        self.store.update_task(task["id"], status="cancelled", result=got, error="抢占安全暂停", finished=True)
        self.store.set_planner_state(preempted_task_id=task["id"])
        rt = TaskRuntime(self.store, self.store.create_task("game", "open_game", {}), logger=lambda m: None)
        self.svc._planner_maybe_resume_coinfarm(rt)
        pending = [t for t in self.store.list_tasks() if t["feature"] == "coinfarm" and t["status"] == "queued"]
        self.assertEqual(pending[0]["payload"], {"rounds": 62, "resume_of": task["id"], "shutdown_after": True})

    def test_continuous_mode_manual_safe_stop_counts_as_finished_and_powers_off(self):
        got, stop, power = self.run_fake({"rounds": 0, "shutdown_after": True},
                                        {"completed_rounds": 7, "stopped_by_user": True})
        self.assertEqual((stop.call_count, power.call_count), (1, 1))
        self.assertTrue(got["auto_shutdown"]["ok"])

    def test_shutdown_rejected_keeps_completed_coin_result_and_reports_not_ok(self):
        got, stop, power = self.run_fake({"rounds": 80, "shutdown_after": True},
                                        {"completed_rounds": 80, "stopped_by_user": False}, shutdown_ok=False)
        self.assertEqual((stop.call_count, power.call_count), (1, 1))
        self.assertFalse(got["auto_shutdown"]["ok"])
        latest = self.store.latest_coinfarm_run()
        self.assertEqual((latest["status"], latest["rounds_completed"], latest["coins_gained"]), ("completed", 80, 1000))
        self.assertFalse(latest["data"]["auto_shutdown"]["ok"])


if __name__ == "__main__":
    unittest.main()
