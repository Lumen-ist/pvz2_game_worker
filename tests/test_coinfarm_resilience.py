from __future__ import annotations

import copy
import os
import shutil
import tempfile
import types
import unittest
from unittest import mock

from pvz2.app import AppService
from pvz2.errors import StepError
from pvz2.framework.runtime import TaskRuntime, TaskWorker
from pvz2.framework.store import Store


class CoinfarmPartialResultTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cf-resilience-")
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.svc = AppService(db_path=os.path.join(self.tmp, "t.db"), start_worker=False,
                              logger=lambda m: None)
        self.addCleanup(self.svc.close)
        self.store = self.svc.store
        self.ctx = types.SimpleNamespace(
            ensure_device=lambda: None,
            adb=types.SimpleNamespace(pidof=lambda pkg: "1234"),
            should_stop=None,
            save_shot=lambda tag: tag + ".png",
        )
        self.svc._make_ctx = lambda rt: self.ctx

    def test_failed_coinfarm_keeps_completed_rounds_balance_and_gain(self):
        task = self.store.create_task("coinfarm", "run", {"rounds": 300})
        claimed = self.store.claim_next_task()
        partial = {
            "requested_rounds": 300, "completed_rounds": 30,
            "coin_balance_before": 258_318, "coin_balance_after": 407_318,
            "coins_gained": 149_000, "stopped_by_user": False,
            "rounds": [{"round": 30, "coins_gained": 5_000}],
        }

        class FailingController:
            def __init__(self, ctx, cfg, **kwargs):
                self.on_checkpoint = kwargs["on_checkpoint"]
                self.last_result = None

            def run(self, rounds):
                self.on_checkpoint(copy.deepcopy(partial))
                self.last_result = copy.deepcopy(partial)
                raise StepError("模拟中途失败")

        worker = TaskWorker(self.store, self.svc._run_coinfarm, logger=lambda m: None)
        with mock.patch("pvz2.coinfarm.controller.CoinfarmController", FailingController):
            worker._run(claimed)
        run = self.store.latest_coinfarm_run()
        self.assertEqual(run["status"], "failed")
        self.assertEqual(run["rounds_completed"], 30)
        self.assertEqual(run["coin_balance_before"], 258_318)
        self.assertEqual(run["coin_balance_after"], 407_318)
        self.assertEqual(run["coins_gained"], 149_000)
        self.assertEqual(run["data"]["rounds"][-1]["round"], 30)
        got = self.store.get_task(task["id"], with_events=True)
        self.assertEqual(got["status"], "failed")
        self.assertEqual(got["result"]["completed_rounds"], 30)
        self.assertEqual(got["result"]["coins_gained"], 149_000)

    def test_controlled_user_stop_is_recorded_as_stopped_not_failed_or_cancelled(self):
        task = self.store.create_task("coinfarm", "run", {"rounds": 20})
        claimed = self.store.claim_next_task()

        def dispatch(t, rt):
            self.store.cancel_task(t["id"])  # 模拟运行期间用户点停止
            return {"completed_rounds": 7, "coins_gained": 35_000,
                    "coin_balance_before": 1_000_000, "coin_balance_after": 1_035_000,
                    "stopped_by_user": True, "exit": {"ok": True}, "rounds": []}

        worker = TaskWorker(self.store, dispatch, logger=lambda m: None)
        worker._run(claimed)
        got = self.store.get_task(task["id"], with_events=True)
        self.assertEqual(got["status"], "stopped")
        self.assertEqual(got["current_step"], "已停止")
        self.assertEqual(got["error"], "")
        self.assertEqual(got["result"]["completed_rounds"], 7)
        self.assertEqual(got["result"]["coins_gained"], 35_000)
        messages = [e["message"] for e in got["events"]]
        self.assertTrue(any("已按用户请求安全停止" in m and "已完成 7 轮" in m for m in messages), messages)
        self.assertFalse(any("收尾阶段收到取消请求" in m for m in messages), messages)


if __name__ == "__main__":
    unittest.main()
