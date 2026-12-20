from __future__ import annotations

import os
import shutil
import unittest
import uuid

from pvz2.adventure.planner import fit_template_to_current_state, validate_template_steps
from pvz2.app import AppService


class TemplatePolicyTest(unittest.TestCase):
    def setUp(self):
        self.svc = AppService.__new__(AppService)
        import json
        self.catalog = json.load(open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "adventure_catalog.json"), encoding="utf-8"))

    def test_template_is_reusable_desired_configuration_not_today_quota(self):
        # 模板可保存"今天不够、重置后要用"的数量/目前不可开始的植物，不拿当前次数卡保存。
        raw = [{"item_id": "adv-039", "priority": 1, "is_fallback": False},
               {"item_id": "adv-039", "priority": 1, "is_fallback": False},
               {"item_id": "adv-039", "priority": 1, "is_fallback": False},
               {"item_id": "adv-016", "priority": 2, "is_fallback": False},
               {"item_id": "adv-016", "priority": 2, "is_fallback": False},
               {"item_id": "adv-006", "priority": 3, "is_fallback": True}]
        steps, err = validate_template_steps(raw, self.catalog)
        self.assertIsNone(err)
        self.assertEqual(len(steps), 6)
        self.assertEqual([x["item_id"] for x in steps], ["adv-039", "adv-039", "adv-039", "adv-016", "adv-016", "adv-006"])
        self.assertEqual([x["priority"] for x in steps], [1, 1, 1, 2, 2, 3])
        self.assertTrue(steps[-1]["is_fallback"])
        self.assertEqual(steps[0]["name"], "宇宙豌豆射手")
        for bad, needle in [([], "至少需要"), ([{"item_id": "nope"}], "未知植物"),
                            ([{"item_id": "adv-039", "priority": 10}], "priority"),
                            ([{"item_id": "adv-039"}]*31, "最多30次")]:
            _, err = validate_template_steps(bad, self.catalog)
            self.assertIn(needle, err)

    def test_fit_template_clips_by_real_today_attempts_and_occupancy(self):
        catalog = self.catalog
        states = {"A": {"status": "available", "remaining_attempts": 1},
                  "B": {"status": "exhausted", "remaining_attempts": 0},
                  "C": {"status": "available", "remaining_attempts": 3}}
        catalog = {"items": [{"id": "A", "name": "A", "duration_seconds": 28800},
                             {"id": "B", "name": "B", "duration_seconds": 7200},
                             {"id": "C", "name": "C", "duration_seconds": 7200}]}
        tpl_steps = ([{"item_id": "A", "priority": 1, "is_fallback": False}]*3
                     + [{"item_id": "B", "priority": 1, "is_fallback": False}]
                     + [{"item_id": "C", "priority": 2, "is_fallback": False}]*2)
        fitted, adjustments = fit_template_to_current_state(tpl_steps, catalog, states, [])
        self.assertEqual([x["item_id"] for x in fitted], ["A", "C", "C"], "今日可用1个A、0个B、2个C（C只需2），顺序/优先级保留")
        by = {x["item_id"]: x for x in adjustments}
        self.assertEqual((by["A"]["requested"], by["A"]["applied"]), (3, 1))
        self.assertEqual((by["B"]["requested"], by["B"]["applied"]), (1, 0))
        self.assertNotIn("C", by)


class DailyTemplateServiceTest(unittest.TestCase):
    def setUp(self):
        base = os.path.join(os.path.dirname(__file__), ".tmp")
        os.makedirs(base, exist_ok=True)
        self.root = os.path.join(base, "templates-" + uuid.uuid4().hex)
        os.makedirs(self.root)
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))
        self.svc = AppService(db_path=os.path.join(self.root, "t.db"), start_worker=False, logger=lambda m: None)
        self.addCleanup(self.svc.close)
        self.store = self.svc.store

    def steps(self):
        return [{"item_id": "adv-002", "priority": 1, "is_fallback": False},
                {"item_id": "adv-002", "priority": 1, "is_fallback": False},
                {"item_id": "adv-016", "priority": 2, "is_fallback": False},
                {"item_id": "adv-006", "priority": 3, "is_fallback": True}]

    def test_template_crud_persists_independent_of_daily_plan_and_updates_by_id(self):
        tpl = self.svc.adventure_template_save(name="A 每日2小时优先", steps=self.steps(),
                                               settings={"auto_shutdown": False, "allow_fallback": True})
        self.assertTrue(tpl["id"].startswith("tpl-"))
        self.assertEqual((tpl["name"], len(tpl["steps"]), tpl["settings"]["auto_shutdown"]), ("A 每日2小时优先", 4, False))
        self.assertEqual(tpl["steps"][0]["name"], "卷心菜投手")
        self.assertIsNone(self.store.current_adventure_plan(), "保存模板不应创建或改动今日计划")
        listed = self.store.list_adventure_plan_templates()
        self.assertEqual([x["id"] for x in listed], [tpl["id"]])
        # 编辑：同id改名、换步骤、设置；created_at不变，不产生重复模板。
        edited = self.svc.adventure_template_save(template_id=tpl["id"], name="B 长时优先",
                                                  steps=[{"item_id": "adv-039", "priority": 0, "is_fallback": False}],
                                                  settings={"auto_shutdown": True, "preempt_coinfarm": False})
        self.assertEqual(edited["id"], tpl["id"])
        self.assertEqual((edited["name"], [x["item_id"] for x in edited["steps"]]), ("B 长时优先", ["adv-039"]))
        self.assertEqual((edited["created_at"], edited["settings"]["preempt_coinfarm"], edited["settings"]["auto_shutdown"]),
                         (tpl["created_at"], False, True))
        self.assertEqual(len(self.svc.adventure_plan_payload()["templates"]), 1)
        # 第二份模板独立保存；删除只删指定模板。
        second = self.svc.adventure_template_save(name="第二套", steps=self.steps()[:1])
        self.assertEqual(len(self.store.list_adventure_plan_templates()), 2)
        self.svc.adventure_template_delete(tpl["id"])
        self.assertEqual([x["id"] for x in self.store.list_adventure_plan_templates()], [second["id"]])
        with self.assertRaises(ValueError):
            self.svc.adventure_template_delete(tpl["id"])
        with self.assertRaises(ValueError):
            self.svc.adventure_template_save(name="", steps=self.steps())

    def test_apply_creates_today_plan_draft_or_starts_with_template_settings(self):
        tpl = self.svc.adventure_template_save(name="每日2/4小时", steps=self.steps(),
                                               settings={"auto_shutdown": False, "preempt_coinfarm": True})
        res = self.svc.adventure_template_apply(tpl["id"], start=False)
        self.assertFalse(res["started"])
        self.assertEqual(res["adjustments"], [])
        plan = res["plan"]
        self.assertEqual(plan["status"], "planning")
        self.assertIn("每日2/4小时", plan["name"])
        self.assertEqual([x["item_id"] for x in plan["steps"]], ["adv-002", "adv-002", "adv-016", "adv-006"])
        self.assertEqual(plan["settings"]["template_id"], tpl["id"])
        self.assertEqual(plan["settings"]["template_name"], "每日2/4小时")
        self.assertFalse(plan["settings"]["auto_shutdown"])
        # 草稿可直接启动；模板本体未因套用被改。
        started = self.svc.adventure_template_apply(tpl["id"], start=True)
        self.assertTrue(started["started"])
        self.assertEqual(started["plan"]["status"], "active")
        self.assertEqual(started["plan"]["id"], plan["id"])
        self.assertEqual(self.store.get_planner_state()["phase"], "queued")
        self.assertIsNotNone(self.store.get_planner_state().get("next_wake_at"))
        self.assertEqual(self.store.get_adventure_plan_template(tpl["id"])["settings"]["auto_shutdown"], False)

    def test_apply_clips_to_today_real_availability_and_reports_each_shortfall(self):
        tpl = self.svc.adventure_template_save(name="想要两次", steps=[
            {"item_id": "adv-002", "priority": 1, "is_fallback": False},
            {"item_id": "adv-002", "priority": 1, "is_fallback": False},
            {"item_id": "adv-009", "priority": 2, "is_fallback": False},
            {"item_id": "adv-016", "priority": 2, "is_fallback": False},
        ])
        import sqlite3
        with sqlite3.connect(self.store.db_path) as c:
            c.execute("UPDATE adventure_states SET status='available',remaining_attempts=1 WHERE item_id='adv-002'")
            c.execute("UPDATE adventure_states SET status='exhausted',remaining_attempts=0 WHERE item_id='adv-009'")
        res = self.svc.adventure_template_apply(tpl["id"], start=False)
        self.assertEqual([x["item_id"] for x in res["plan"]["steps"]], ["adv-002", "adv-016"])
        by = {x["item_id"]: x for x in res["adjustments"]}
        self.assertEqual((by["adv-002"]["requested"], by["adv-002"]["applied"]), (2, 1))
        self.assertEqual((by["adv-009"]["requested"], by["adv-009"]["applied"]), (1, 0))
        self.assertIn("最多还能安排 1 次", by["adv-002"]["reason"])
        self.assertIn("模板「想要两次」", res["summary"])
        self.assertIn("裁剪2种", res["summary"])
        # 原模板仍保留期望的4步，不因今天裁剪而丢失配置。
        self.assertEqual(len(self.store.get_adventure_plan_template(tpl["id"])["steps"]), 4)

    def test_apply_never_overwrites_running_or_needs_attention_plan(self):
        tpl = self.svc.adventure_template_save(name="模板", steps=self.steps())
        current = self.svc.adventure_plan_save(self.steps()[:1], name="今天的活跃计划")
        self.svc.adventure_plan_action("start", current["id"])
        before = self.store.current_adventure_plan()
        with self.assertRaises(ValueError) as cm:
            self.svc.adventure_template_apply(tpl["id"], start=True)
        self.assertIn("仍在执行/待处理", str(cm.exception))
        after = self.store.current_adventure_plan()
        self.assertEqual((after["id"], after["status"], after["name"]), (before["id"], "active", "今天的活跃计划"))
        self.assertEqual([x["item_id"] for x in after["steps"]], ["adv-002"])
        # 模板可在计划运行时独立修改，不会影响正在跑的今日步骤。
        edited = self.svc.adventure_template_save(template_id=tpl["id"], name="改过名", steps=self.steps())
        self.assertEqual(edited["name"], "改过名")
        self.assertEqual([x["item_id"] for x in self.store.current_adventure_plan()["steps"]], ["adv-002"])

    def test_zero_feasible_template_changes_nothing_and_delete_does_not_alter_applied_plan(self):
        tpl = self.svc.adventure_template_save(name="目前做不了", steps=[{"item_id": "adv-009", "priority": 1, "is_fallback": False}])
        import sqlite3
        with sqlite3.connect(self.store.db_path) as c:
            c.execute("UPDATE adventure_states SET status='exhausted',remaining_attempts=0 WHERE item_id='adv-009'")
        with self.assertRaises(ValueError) as cm:
            self.svc.adventure_template_apply(tpl["id"], start=True)
        self.assertIn("没有可安排", str(cm.exception))
        self.assertIsNone(self.store.current_adventure_plan())
        # 另一套可套用，之后删除模板不影响已复制的今日步骤/设置。
        good = self.svc.adventure_template_save(name="可套用", steps=[{"item_id": "adv-002", "priority": 1, "is_fallback": False}])
        plan = self.svc.adventure_template_apply(good["id"], start=False)["plan"]
        self.svc.adventure_template_delete(good["id"])
        now = self.store.current_adventure_plan()
        self.assertEqual((now["id"], [x["item_id"] for x in now["steps"]]), (plan["id"], ["adv-002"]))
        self.assertEqual(now["settings"]["template_name"], "可套用")


if __name__ == "__main__":
    unittest.main()
