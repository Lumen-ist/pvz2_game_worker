from __future__ import annotations

import os
import shutil
import tempfile
import time
import unittest
import uuid

from pvz2.app import AppService
from pvz2.framework.runtime import TaskCancelled, TaskRuntime, TaskWorker
from pvz2.framework.store import Store


class StoreRuntimeTest(unittest.TestCase):
    def setUp(self):
        tmp_root = os.path.join(os.path.dirname(__file__), ".tmp")
        os.makedirs(tmp_root, exist_ok=True)
        self.run_dir = os.path.join(tmp_root, "store-" + uuid.uuid4().hex)
        os.makedirs(self.run_dir, exist_ok=True)
        self.addCleanup(lambda: shutil.rmtree(self.run_dir, ignore_errors=True))
        self.db = os.path.join(self.run_dir, "test.db")
        self.store = Store(self.db)

    def tearDown(self):
        pass

    def test_seed_baseline(self):
        svc = AppService(db_path=self.db, start_worker=False, logger=lambda m: None)
        s = svc.overview()["adventure"]["summary"]
        self.assertEqual((s["total"], s["available"], s["exploring"], s["completed"], s["exhausted"], s["locked"]),
                         (40, 40, 0, 0, 0, 0))
        self.assertEqual(svc.overview()["adventure"]["idle_squads"], 4)
        svc.close()

    def test_scan_transitions_keep_attempts_and_derive_idle(self):
        obs = [{"item_id": "adv-002", "status": "exploring", "slot": 1, "confidence": .96, "evidence": {}}]
        res = self.store.apply_adventure_scan(obs)
        st = self.store.adventure_state_map()["adv-002"]
        self.assertEqual(st["status"], "exploring")
        self.assertEqual(st["remaining_attempts"], 2)      # 最新盘点；出发不立即扣次数
        self.assertEqual(self.store.get_meta("idle_squads"), "3")
        self.assertEqual(len(res["changed"]), 1)

        obs[0]["status"] = "completed"
        self.store.apply_adventure_scan(obs)
        st = self.store.adventure_state_map()["adv-002"]
        self.assertEqual((st["status"], st["remaining_attempts"]), ("completed", 2))
        self.assertEqual(self.store.get_meta("idle_squads"), "3")  # 已完成待领取仍占小队

        obs[0]["status"] = "available"
        self.store.apply_adventure_scan(obs)
        self.assertEqual(self.store.get_meta("idle_squads"), "4")  # 领取释放

    def test_mark_started_keeps_attempts_and_decrements_idle(self):
        res = self.store.mark_exploration_started("adv-002")
        self.assertEqual(res, {"item_id": "adv-002", "status": "exploring", "remaining_attempts": 2, "idle_squads": 3})

    def test_exhausted_and_locked_or_unknown_never_selectable(self):
        # 当前全部已解锁；在隔离临时库模拟某位置今天次数耗尽/尚未解锁，不改变真实盘点。
        with self.store._conn() as c:
            c.execute("UPDATE adventure_states SET status='exhausted',remaining_attempts=0 WHERE item_id='adv-009'")
            c.execute("UPDATE adventure_states SET status='locked',remaining_attempts=0 WHERE item_id='adv-021'")
        svc = AppService(db_path=self.db, start_worker=False, logger=lambda m: None)
        for bad in ("adv-009", "adv-021"):
            ids, err = svc.validate_explore_ids([bad])
            self.assertEqual(ids, [])
            self.assertIn("只能选择", err)
        self.assertIsNone(svc.validate_explore_ids(["adv-001"])[1])
        self.assertTrue(svc.validate_explore_ids([f"adv-{i:03d}" for i in range(1, 6)])[1])
        self.assertIn("空闲小队", svc.validate_explore_ids([f"adv-{i:03d}" for i in range(1, 6)])[1])
        self.assertIsNotNone(svc.validate_explore_ids(["adv-001", "adv-001"])[1])
        svc.close()

    def test_catalog_observation_writes_real_attempts_only_when_supplied(self):
        self.store.apply_adventure_scan([{"item_id": "adv-040", "status": "available", "remaining_attempts": 4}], source="test")
        self.assertEqual(self.store.adventure_state_map()["adv-040"]["remaining_attempts"], 4)
        # 普通只读扫描不带次数时保留旧值。
        self.store.apply_adventure_scan([{"item_id": "adv-040", "status": "available"}], source="test")
        self.assertEqual(self.store.adventure_state_map()["adv-040"]["remaining_attempts"], 4)

    def test_unknown_scan_preserves_last_known(self):
        obs = [{"item_id": "adv-001", "status": "unknown", "slot": 0, "confidence": 0, "evidence": {}}]
        self.store.apply_adventure_scan(obs)
        st = self.store.adventure_state_map()["adv-001"]
        self.assertEqual((st["status"], st["remaining_attempts"]), ("available", 5))

    def test_worker_runs_tasks_serially_and_records_events(self):
        seen = []

        def dispatch(task, rt):
            seen.append(task["id"])
            rt.log("hello")
            return {"done": True}

        worker = TaskWorker(self.store, dispatch)
        worker.start()
        try:
            t1 = self.store.create_task("adventure", "scan", {})
            worker.wake()
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                cur = self.store.get_task(t1["id"], with_events=True)
                if cur["status"] == "succeeded":
                    break
                time.sleep(0.03)
            self.assertEqual(cur["status"], "succeeded")
            self.assertEqual(cur["result"]["done"], True)
            self.assertTrue(any(e["message"] == "hello" for e in cur["events"]))
            self.assertEqual(seen, [t1["id"]])
        finally:
            worker.stop()

    def test_worker_failure_is_persisted(self):
        def dispatch(task, rt):
            raise ValueError("模拟失败")

        worker = TaskWorker(self.store, dispatch)
        worker.start()
        try:
            t1 = self.store.create_task("adventure", "scan", {})
            worker.wake()
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                cur = self.store.get_task(t1["id"], with_events=True)
                if cur["status"] == "failed":
                    break
                time.sleep(0.03)
            self.assertEqual(cur["status"], "failed")
            self.assertIn("模拟失败", cur["error"])
        finally:
            worker.stop()

    def test_queued_cancel_and_no_auto_replay_orphans(self):
        t = self.store.create_task("adventure", "scan", {})
        r = self.store.cancel_task(t["id"])
        self.assertEqual(r, {"ok": True, "status": "cancelled"})
        self.assertTrue(self.store.is_cancel_requested(t["id"]))
        # 模拟进程崩溃留下 running 任务：重启只标记失败，不自动重放。
        t2 = self.store.create_task("adventure", "explore", {"item_ids": ["adv-001"]})
        claimed = self.store.claim_next_task()
        self.assertEqual(claimed["id"], t2["id"])
        self.store.recover_orphans()
        after = self.store.get_task(t2["id"])
        self.assertEqual(after["status"], "failed")
        self.assertIn("未自动重放", after["error"])

    def test_running_cancel_checked_at_safe_point(self):
        t = self.store.create_task("adventure", "explore", {"item_ids": ["adv-001"]})
        claimed = self.store.claim_next_task()
        self.assertEqual(self.store.cancel_task(t["id"])["status"], "cancel_requested")
        rt = TaskRuntime(self.store, claimed)
        with self.assertRaises(TaskCancelled):
            rt.check_cancel()


if __name__ == "__main__":
    unittest.main()
