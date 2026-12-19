from __future__ import annotations

import os
import shutil
import types
import unittest
import uuid
from datetime import datetime, timedelta
from unittest import mock

from pvz2.adventure.planner import choose_dispatch, recommend_order, validate_plan_steps
from pvz2.app import AppService
from pvz2.framework.runtime import TaskRuntime


class PlannerPolicyTest(unittest.TestCase):
    def setUp(self):
        import json
        self.catalog = json.load(open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "adventure_catalog.json"), encoding="utf-8"))
        self.by = {x["id"]: x for x in self.catalog["items"]}

    def test_recommend_priority_then_long_duration_first_and_stable(self):
        steps = [
            {"item_id": "adv-002", "priority": 1},   # 2h
            {"item_id": "adv-039", "priority": 1},   # 8h 宇宙豌豆
            {"item_id": "adv-001", "priority": 0},   # 最高优先
            {"item_id": "adv-015", "priority": 2},   # 8h
            {"item_id": "adv-013", "priority": 1},   # 2h，同长时保持原顺序
        ]
        got = recommend_order(steps, self.catalog)
        self.assertEqual([x["item_id"] for x in got], ["adv-001", "adv-039", "adv-002", "adv-013", "adv-015"])
        self.assertEqual(self.by["adv-039"]["duration_seconds"], 28800)

    def test_dynamic_dispatch_capacity_same_plant_lock_attempts_and_fallback(self):
        steps = [
            {"id": 1, "item_id": "A", "is_fallback": False},
            {"id": 2, "item_id": "A", "is_fallback": False},
            {"id": 3, "item_id": "B", "is_fallback": False},
            {"id": 4, "item_id": "C", "is_fallback": False},
            {"id": 5, "item_id": "D", "is_fallback": False},
            {"id": 6, "item_id": "E", "is_fallback": True},
            {"id": 7, "item_id": "F", "is_fallback": True},
        ]
        available = {"A": 3, "B": 2, "C": 1, "D": 0, "E": 1, "F": None}
        chosen = choose_dispatch(steps, set(), 4, available)
        self.assertEqual([s["id"] for s in chosen], [1, 3, 4, 6], "主请求优先，D次数0/F次数未知不派，E补位填最后槽")
        # t=2h：B/C完成，A仍锁且剩约6h；B可再派一次（不能同时派两次），A的副本被跳过。
        chosen2 = choose_dispatch([steps[1], steps[3], steps[5]], {"A"}, 3, {"A": 3, "B": 1, "E": 1})
        # steps[1] A#2被锁；steps[3] C已经不再在planned里(这里故意给错也由available/幂等层保护)，补位E可用。
        self.assertNotIn(1, [s["id"] for s in chosen2])
        # 正常队列只剩A#2、B#2、E：应该选B和E，让一个槽空闲，不能违反同植物互斥。
        remaining = [steps[1], {"id": 8, "item_id": "B", "is_fallback": False}, steps[5]]
        chosen3 = choose_dispatch(remaining, {"A"}, 3, {"A": 3, "B": 1, "E": 1})
        self.assertEqual([s["id"] for s in chosen3], [8, 6])
        # 不允许补位时只派主请求，剩余槽空着。
        chosen4 = choose_dispatch(remaining, {"A"}, 3, {"A": 3, "B": 1, "E": 1}, allow_fallback=False)
        self.assertEqual([s["id"] for s in chosen4], [8])

    def test_validate_attempts_unknown_and_active_reservations(self):
        state = {"A": {"status": "available", "remaining_attempts": 2},
                 "B": {"status": "available", "remaining_attempts": None},
                 "C": {"status": "available", "remaining_attempts": 0}}
        catalog = {"items": [{"id": "A", "duration_seconds": 7200}, {"id": "B", "duration_seconds": 7200},
                             {"id": "C", "duration_seconds": 28800}]}
        good, err = validate_plan_steps([{"item_id": "A", "priority": 1, "is_fallback": False},
                                        {"item_id": "A", "priority": 1, "is_fallback": False}], catalog, state, [])
        self.assertIsNone(err)
        self.assertEqual(len(good), 2)
        _, err = validate_plan_steps([{"item_id": "A"}]*3, catalog, state, [])
        self.assertIn("最多还能安排 2 次", err)
        _, err = validate_plan_steps([{"item_id": "B"}], catalog, state, [])
        self.assertIn("剩余次数未知", err)
        active_state = {**state, "A": {"status": "exploring", "remaining_attempts": 2}}
        _, err = validate_plan_steps([{"item_id": "A"}, {"item_id": "A"}], catalog, active_state, [{"item_id": "A"}])
        self.assertIn("最多还能安排 1 次", err)
        # 最新状态已经available，但活跃runs表还残留旧记录：绝不能再把次数预留成0。
        good_stale, stale_err = validate_plan_steps([{"item_id": "A"}, {"item_id": "A"}], catalog, state, [{"item_id": "A"}])
        self.assertIsNone(stale_err)
        self.assertEqual(len(good_stale), 2)
        _, err = validate_plan_steps([{"item_id": "A", "priority": 99}], catalog, state, [])
        self.assertIn("priority", err)
        _, err = validate_plan_steps([{"item_id": "C", "is_fallback": False}], catalog, state, [])
        self.assertIn("最多还能安排 0 次", err)
        external = {"A": {"status": "exploring", "remaining_attempts": 2}}
        _, err = validate_plan_steps([{"item_id": "A"}, {"item_id": "A"}], catalog, external, [])
        self.assertIn("最多还能安排 1 次", err, "手工/旧进行中记录也占用同植物次数")


class PlannerStoreTest(unittest.TestCase):
    def setUp(self):
        base = os.path.join(os.path.dirname(__file__), ".tmp")
        os.makedirs(base, exist_ok=True)
        self.root = os.path.join(base, "planner-" + uuid.uuid4().hex)
        os.makedirs(self.root)
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))
        self.svc = AppService(db_path=os.path.join(self.root, "t.db"), start_worker=False, logger=lambda m: None)
        self.addCleanup(self.svc.close)
        self.store = self.svc.store

    def test_plan_edits_preserve_active_steps_and_order(self):
        plan = self.svc.adventure_plan_save([
            {"item_id": "adv-039", "priority": 1}, {"item_id": "adv-039", "priority": 1},
            {"item_id": "adv-002", "priority": 2}, {"item_id": "adv-005", "priority": 2, "is_fallback": False},
        ])
        self.assertEqual([s["item_id"] for s in plan["steps"]], ["adv-039", "adv-039", "adv-002", "adv-005"])
        first = plan["steps"][0]
        self.store.mark_exploration_started(first["item_id"])
        run = self.store.create_adventure_run(plan_id=plan["id"], step_id=first["id"], item_id=first["item_id"],
                                              started_at="2026-12-17T20:00:00+08:00", duration_seconds=28800)
        self.assertEqual(run["due_at"], "2026-12-18T04:00:00+08:00")
        # 重排只替换planned；正在跑的adv-039不能被改掉/删除，其他待命按新顺序写回。
        plan2 = self.svc.adventure_plan_save([
            {"item_id": "adv-006", "priority": 1}, {"item_id": "adv-002", "priority": 2},
            {"item_id": "adv-002", "priority": 2},
        ], settings={"auto_shutdown": False})
        self.assertEqual(plan2["id"], plan["id"])
        self.assertEqual([(s["item_id"], s["state"]) for s in plan2["steps"]],
                         [("adv-039", "active"), ("adv-006", "planned"), ("adv-002", "planned"), ("adv-002", "planned")])
        self.assertFalse(plan2["settings"]["auto_shutdown"])
        claimed = self.store.update_adventure_run(run["id"], status="claimed", claimed_at="2026-12-18T04:00:05+08:00")
        self.assertEqual(claimed["status"], "claimed")
        self.assertEqual(self.store.list_adventure_plan_steps(plan["id"])[0]["state"], "done")
        self.assertEqual(self.store.active_adventure_runs(plan["id"]), [])
        self.assertEqual(self.store.current_adventure_plan()["status"], "planning")

    def test_task_priority_and_cooperative_preemption_marker(self):
        low = self.store.create_task("coinfarm", "run", {"rounds": 2})
        high = self.store.create_task("adventure", "plan_cycle", {}, priority=100)
        self.assertEqual(self.store.claim_next_task()["id"], high["id"])
        self.assertEqual(self.store.claim_next_task()["id"], low["id"])
        res = self.store.request_preemption(low["id"], "到期抢占测试")
        self.assertTrue(res["ok"])
        t = self.store.get_task(low["id"])
        self.assertEqual((t["status"], t["cancel_requested"], t["preempt_requested"]), ("cancel_requested", True, True))
        self.assertTrue(self.store.is_preempt_requested(low["id"]))
        # 用户自己取消的任务不算调度抢占。
        user = self.store.create_task("coinfarm", "run", {"rounds": 1})
        self.store.claim_next_task()
        self.store.cancel_task(user["id"])
        self.assertFalse(self.store.is_preempt_requested(user["id"]))


class PlannerExecutionTest(unittest.TestCase):
    def setUp(self):
        base = os.path.join(os.path.dirname(__file__), ".tmp")
        os.makedirs(base, exist_ok=True)
        self.root = os.path.join(base, "planner-cycle-" + uuid.uuid4().hex)
        os.makedirs(self.root)
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))
        self.svc = AppService(db_path=os.path.join(self.root, "t.db"), start_worker=False, logger=lambda m: None)
        self.addCleanup(self.svc.close)
        self.store = self.svc.store
        self.shutdown = mock.Mock(return_value={"ok": True})
        self.og = mock.patch("pvz2.modules.open_game.OpenGame")
        self.og_inst = self.og.start()
        self.og_inst.return_value.run.return_value = True
        self.addCleanup(self.og.stop)
        self.shut_patch = mock.patch("pvz2.device_power.shutdown_mumu", self.shutdown)
        self.shut_patch.start()
        self.addCleanup(self.shut_patch.stop)
        stopped = []
        fake_ctx = types.SimpleNamespace(cfg={"game": {"package": "pkg"}}, ensure_device=lambda: None,
                                         adb=types.SimpleNamespace(force_stop=lambda pkg: stopped.append(pkg)))
        self.svc._make_ctx = lambda rt: fake_ctx

        def fake_claim(task, rt):
            states = self.store.adventure_state_map()
            claimed = []
            for r in self.store.active_adventure_runs():
                due = datetime.fromisoformat(r["due_at"])
                if due <= datetime.now().astimezone() and states[r["item_id"]]["status"] == "exploring":
                    self.store.mark_adventure_claimed(r["item_id"], source="test_claim")
                    claimed.append(r["item_id"])
            return {"claimed_ids": claimed, "reconciled_ids": [], "skipped_ids": [], "ad_watched": False}

        def fake_explore(task, rt):
            ids = task["payload"]["item_ids"]
            started = []
            for iid in ids:
                st = self.store.adventure_state_map()[iid]
                if st["status"] == "available" and int(self.store.get_meta("idle_squads", "0")) > 0:
                    self.store.mark_exploration_started(iid)
                    started.append(iid)
            if len(started) != len(ids):
                raise AssertionError("夹具不应出现不可开始项")
            return {"started": started, "results": [], "screen_cleanup": {"closed": True}}

        self.svc._run_adventure_claim = fake_claim
        self.svc._run_adventure_explore = fake_explore
        self.stopped = stopped

    def make_task(self):
        t = self.store.create_task("adventure", "plan_cycle", {}, priority=100)
        return t, TaskRuntime(self.store, t, logger=lambda m: None)

    def test_cycle_claim_three_short_keeps_long_locked_and_only_fills_eligible(self):
        plan = self.svc.adventure_plan_save([
            {"item_id": "adv-039", "priority": 1}, {"item_id": "adv-039", "priority": 1},
            {"item_id": "adv-002", "priority": 1}, {"item_id": "adv-002", "priority": 1},
            {"item_id": "adv-005", "priority": 1}, {"item_id": "adv-006", "priority": 1},
        ])
        self.svc.adventure_plan_action("start", plan["id"])
        task, rt = self.make_task()
        r1 = self.svc._run_adventure_plan_cycle(task, rt)
        self.assertEqual([x["item_id"] for x in r1["started"]], ["adv-039", "adv-002", "adv-005", "adv-006"])
        self.assertEqual(len(self.store.active_adventure_runs()), 4)
        self.assertEqual(self.store.get_meta("idle_squads"), "0")
        self.assertEqual(r1["power"]["mumu_shutdown"], {"ok": True})
        self.assertEqual(self.shutdown.call_count, 1)
        # 模拟2h到期；adv039(8h)仍远未到期，locked。
        now = datetime.now().astimezone()
        for r in self.store.active_adventure_runs():
            if r["item_id"] != "adv-039":
                self.store.update_adventure_run(r["id"], due_at=(now - timedelta(seconds=90)).isoformat(timespec="seconds"), status="due")
        task2, rt2 = self.make_task()
        r2 = self.svc._run_adventure_plan_cycle(task2, rt2)
        self.assertEqual(set(r2["claimed"]), {"adv-002", "adv-005", "adv-006"})
        self.assertEqual([x["item_id"] for x in r2["started"]], ["adv-002"])
        runs = self.store.active_adventure_runs()
        self.assertEqual(sorted(r["item_id"] for r in runs), ["adv-002", "adv-039"])
        self.assertEqual(self.store.get_meta("idle_squads"), "2", "只补1个合格主请求：B#2；A同名被锁，没有乱补/超派")
        active_step = [s for s in self.store.current_adventure_plan()["steps"] if s["state"] == "active"]
        self.assertEqual(sorted(s["item_id"] for s in active_step), ["adv-002", "adv-039"])
        self.assertEqual(self.store.get_planner_state()["phase"], "waiting")
        # 原8h长任务不被关停/重置，只是继续运行；下一唤醒应是新2h的到期时间早于原8h。
        a = next(r for r in runs if r["item_id"] == "adv-039")
        b = next(r for r in runs if r["item_id"] == "adv-002")
        self.assertLess(datetime.fromisoformat(b["due_at"]), datetime.fromisoformat(a["due_at"]))
        self.assertEqual(self.store.get_planner_state()["next_wake_at"], b["due_at"])

    def test_not_ready_wait_retries_not_claims_or_attention_after_late_limit(self):
        plan = self.svc.adventure_plan_save([{"item_id": "adv-002", "priority": 1}])
        self.svc.adventure_plan_action("start", plan["id"])
        task, rt = self.make_task()
        self.svc._run_adventure_plan_cycle(task, rt)
        run = self.store.active_adventure_runs()[0]
        due = datetime.now().astimezone() - timedelta(seconds=60)
        self.store.update_adventure_run(run["id"], due_at=due.isoformat(timespec="seconds"), status="due")
        # claim夹具不领（仍exploring），相当于计时边界；应重试而不标claimed。
        self.svc._run_adventure_claim = lambda task, rt: {"claimed_ids": [], "reconciled_ids": [], "skipped_ids": ["adv-002"], "ad_watched": False}
        task2, rt2 = self.make_task()
        r2 = self.svc._run_adventure_plan_cycle(task2, rt2)
        self.assertTrue(r2.get("retry_due"))
        self.assertEqual(self.store.get_planner_state()["phase"], "waiting_retry")
        self.assertEqual(self.store.current_adventure_plan()["status"], "active")
        self.assertEqual(self.store.active_adventure_runs()[0]["status"], "due")
        # 超过允许延迟→需处理，不再无限开机。
        very_late = datetime.now().astimezone() - timedelta(minutes=25)
        self.store.update_adventure_run(run["id"], due_at=very_late.isoformat(timespec="seconds"))
        task3, rt3 = self.make_task()
        r3 = self.svc._run_adventure_plan_cycle(task3, rt3)
        self.assertEqual(self.store.current_adventure_plan()["status"], "needs_attention")
        self.assertEqual(self.store.get_planner_state()["phase"], "needs_attention")
        self.assertTrue(r3["power"]["mumu_shutdown"]["ok"])

    def test_final_claim_exhaustion_is_success_and_next_items_and_planned_batch_continue(self):
        # 复现12-19：只空闲2队、闪电芦苇只剩最后1次；它领完后变exhausted，旧代码报错
        # 导致后面的卷心菜不领、待命磁力菇也不派出。
        with self.store._conn() as c:
            c.execute("UPDATE adventure_states SET status='available',remaining_attempts=1,source='test' WHERE item_id='adv-009'")
        self.store.set_meta("idle_squads", "2")
        plan = self.svc.adventure_plan_save([
            {"item_id": "adv-009", "priority": 1}, {"item_id": "adv-002", "priority": 1},
            {"item_id": "adv-016", "priority": 1},
        ])
        self.svc.adventure_plan_action("start", plan["id"])
        task, rt = self.make_task()
        r1 = self.svc._run_adventure_plan_cycle(task, rt)
        self.assertEqual([x["item_id"] for x in r1["started"]], ["adv-009", "adv-002"])
        self.assertEqual(self.store.get_meta("idle_squads"), "0")
        self.assertIn("adv-016", [s["item_id"] for s in self.store.list_adventure_plan_steps(plan["id"], "planned")])
        now = datetime.now().astimezone()
        for r in self.store.active_adventure_runs():
            self.store.update_adventure_run(r["id"], due_at=(now - timedelta(seconds=30)).isoformat(timespec="seconds"), status="due")
        task2, rt2 = self.make_task()
        r2 = self.svc._run_adventure_plan_cycle(task2, rt2)
        self.assertEqual(set(r2["claimed"]), {"adv-009", "adv-002"}, "闪电芦苇最终次数耗尽也必须记为成功领取，然后继续处理下一项")
        final = self.store.adventure_state_map()["adv-009"]
        self.assertEqual((final["status"], final["remaining_attempts"]), ("exhausted", 0))
        self.assertEqual(self.store.get_meta("idle_squads"), "1", "两队已领奖释放2槽，再派磁力菇占1槽")
        self.assertEqual([x["item_id"] for x in r2["started"]], ["adv-016"], "下一批待命计划必须继续派出")
        self.assertEqual([r["item_id"] for r in self.store.active_adventure_runs()], ["adv-016"])
        steps = {s["item_id"]: s["state"] for s in self.store.current_adventure_plan()["steps"]}
        self.assertEqual(steps, {"adv-009": "done", "adv-002": "done", "adv-016": "active"})
        self.assertEqual(self.store.current_adventure_plan()["status"], "active")
        self.assertEqual(self.store.get_planner_state()["phase"], "waiting")
        self.assertEqual(self.store.get_planner_state()["next_wake_at"], self.store.active_adventure_runs()[0]["due_at"])

    def test_due_preempts_running_coinfarm_and_creates_remaining_rounds_continuation(self):
        plan = self.svc.adventure_plan_save([{"item_id": "adv-002", "priority": 1}])
        self.svc.adventure_plan_action("start", plan["id"])
        ct = self.store.create_task("coinfarm", "run", {"rounds": 50})
        claimed = self.store.claim_next_task()
        self.assertEqual(claimed["id"], ct["id"])
        self.svc._adventure_planner_tick()
        t = self.store.get_task(ct["id"])
        self.assertTrue(t["preempt_requested"])
        self.assertEqual(self.store.get_planner_state()["phase"], "preempt_requested")
        # Worker取消终态 + controller结果：完成18轮，有设备轮次事实。
        self.store.update_task(ct["id"], status="cancelled", result={"completed_rounds": 18, "stopped_by_user": True, "interrupted_by_planner": True}, error="暂停", finished=True)
        rt = TaskRuntime(self.store, self.store.create_task("adventure", "scan", {}), logger=lambda m: None)
        self.svc._planner_maybe_resume_coinfarm(rt)
        tasks = [x for x in self.store.list_tasks() if x["feature"] == "coinfarm" and x["status"] == "queued"]
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["payload"], {"rounds": 32, "resume_of": ct["id"]})
        self.assertEqual(tasks[0]["priority"], 45)
        self.assertIsNone(self.store.get_planner_state().get("preempted_task_id"))


if __name__ == "__main__":
    unittest.main()
