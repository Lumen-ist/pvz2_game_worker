from __future__ import annotations

import os
import shutil
import unittest
import uuid

from pvz2.adventure.attempts import analyze_remaining_attempts, read_remaining_attempts
from pvz2.adventure.vision import RowObservation, merge_pages, parse_page
from pvz2.app import AppService
from pvz2.vision import Matcher, load_rgb

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REF = os.path.join(ROOT, "refs", "adventure")
SLOTS = (442, 682, 920)


class RealRemainingAttemptsVisionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import json
        with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
            cls.cfg = json.load(f)
        cls.matcher = Matcher(os.path.join(ROOT, "assets", "templates"), cls.cfg["templates"])
        # 六次真实领取后同屏截图；数字由实际画面逐格人工核对。None=该格背景过暗/无可靠单字。
        cls.truth = {
            "20261217_211415_adv_claim_adv-002_received.png": [5, 4, 5],
            "20261217_211426_adv_claim_adv-005_received.png": [3, 4, None],
            "20261217_211436_adv_claim_adv-006_received.png": [3, 4, 4],
            "20261217_233248_adv_claim_adv-039_received.png": [5, 2, 1],
            "20261218_110500_adv_claim_adv-016_received.png": [5, 2, 2],
            "20261218_110958_adv_claim_adv-039_received.png": [5, 2, 1],
        }

    def test_real_digits_1_to_5_across_backgrounds_and_low_confidence_abstains(self):
        checked = 0
        for name, wanted in self.truth.items():
            rgb = load_rgb(os.path.join(REF, name))
            got = [read_remaining_attempts(rgb, slot) for slot in range(3)]
            self.assertEqual(got, wanted, name)
            for slot, value in enumerate(wanted):
                detail = analyze_remaining_attempts(rgb, slot)
                if value is not None:
                    checked += 1
                    self.assertGreaterEqual(detail["confidence"], 0.72, (name, slot, detail))
                    self.assertGreaterEqual(detail["margin"], 0.08, (name, slot, detail))
                    self.assertEqual(detail["box"][2] >= 11 and detail["box"][3] >= 30, True)
                else:
                    self.assertIsNone(detail.get("value"))
        self.assertEqual(checked, 17)

    def test_parse_page_and_merge_attach_real_remaining_attempts(self):
        for name, wanted in self.truth.items():
            rgb = load_rgb(os.path.join(REF, name))
            page = parse_page(rgb, self.matcher, 0.75)
            self.assertEqual([r.remaining_attempts for r in page.rows], wanted, name)
            # JSON可直接交给扫描持久化层。
            as_dict = [r.as_dict() for r in page.rows]
            self.assertEqual([r["remaining_attempts"] for r in as_dict], wanted)
            for slot, value in enumerate(wanted):
                if value is not None:
                    self.assertEqual(page.rows[slot].evidence["remaining_attempts_ocr"]["value"], value)
        top = parse_page(load_rgb(os.path.join(REF, "20261218_110958_adv_claim_adv-039_received.png")), self.matcher, 0.75)
        merged = merge_pages(top, top, 3)
        self.assertEqual([r.remaining_attempts for r in merged], [5, 2, 1])

    def test_blank_or_missing_digit_returns_none_never_guesses_zero(self):
        rgb = load_rgb(os.path.join(REF, "20261218_110958_adv_claim_adv-039_received.png")).copy()
        for cy in SLOTS:
            rgb[cy - 112:cy - 64, 816:856] = 0
        for slot in range(3):
            detail = analyze_remaining_attempts(rgb, slot)
            self.assertIsNone(detail.get("value"))
            self.assertIn(detail.get("reason"), ("no_single_digit",))
        self.assertIsNone(read_remaining_attempts(rgb, 7))


class RealAttemptsPersistenceTest(unittest.TestCase):
    def setUp(self):
        base = os.path.join(os.path.dirname(__file__), ".tmp")
        os.makedirs(base, exist_ok=True)
        self.root = os.path.join(base, "attempts-" + uuid.uuid4().hex)
        os.makedirs(self.root)
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))
        self.svc = AppService(db_path=os.path.join(self.root, "t.db"), start_worker=False, logger=lambda m: None)
        self.addCleanup(self.svc.close)
        self.store = self.svc.store

    def state(self, item="adv-039"):
        return self.store.adventure_state_map()[item]

    def test_cross_day_restored_count_observed_after_claim_wins_over_local_decrement(self):
        # adv-039初始2：第一次领奖后实屏读1，出发探险仍显示1。
        started = self.store.mark_exploration_started("adv-039")
        self.assertEqual((started["status"], started["remaining_attempts"], started["idle_squads"]), ("exploring", 2, 3))
        first = self.store.mark_adventure_claimed("adv-039", observed_remaining_attempts=1)
        self.assertEqual((first["remaining_attempts"], first["remaining_attempts_source"], first["idle_squads"]), (1, "screen_ocr", 4))
        self.store.mark_exploration_started("adv-039")
        self.assertEqual(self.state()["remaining_attempts"], 1)
        # 跨日后游戏恢复过次数；第二次领奖同一实屏仍清楚显示1。旧逻辑1-1=0正是本次BUG。
        second = self.store.mark_adventure_claimed("adv-039", observed_remaining_attempts=1)
        self.assertEqual(second["remaining_attempts"], 1)
        self.assertEqual(second["remaining_attempts_source"], "screen_ocr")
        self.assertEqual(second["idle_squads"], 4)
        row = self.state()
        self.assertEqual((row["status"], row["remaining_attempts"]), ("available", 1))
        self.assertEqual(row["details"]["last_claimed_estimate"]["remaining_attempts_source"], "screen_ocr")
        self.assertTrue(self.store.adventure_state_map()["adv-039"]["remaining_attempts"] > 0)

    def test_no_ocr_falls_back_to_old_decrement_but_marks_source_unknown(self):
        self.store.mark_exploration_started("adv-039")
        result = self.store.mark_adventure_claimed("adv-039", observed_remaining_attempts=None)
        self.assertEqual((result["remaining_attempts"], result["remaining_attempts_source"], result["status"]), (1, "local_decrement_fallback", "available"))
        self.store.mark_exploration_started("adv-039")
        result2 = self.store.mark_adventure_claimed("adv-039", observed_remaining_attempts=None)
        self.assertEqual((result2["remaining_attempts"], result2["remaining_attempts_source"], result2["status"], result2["idle_squads"]), (0, "local_decrement_fallback", "exhausted", 4))
        self.assertEqual((self.state()["status"], self.state()["remaining_attempts"]), ("exhausted", 0))
        # 再次对账同一个已耗尽项目必须幂等：不重复释放小队。
        again = self.store.mark_adventure_claimed("adv-039", observed_remaining_attempts=0)
        self.assertFalse(again["changed"])
        self.assertTrue(again["already_exhausted"])
        self.assertEqual(int(self.store.get_meta("idle_squads")), 4)

    def test_real_ocr_zero_after_final_claim_saves_exhausted_and_releases_once(self):
        # 闪电芦苇最后一次：实屏已到“探险次数耗尽”，OCR语义值0。
        with self.store._conn() as c:
            c.execute("UPDATE adventure_states SET status='exploring',remaining_attempts=1 WHERE item_id='adv-009'")
            c.execute("UPDATE app_state SET value='0' WHERE key='idle_squads'")
        result = self.store.mark_adventure_claimed("adv-009", observed_remaining_attempts=0, evidence={"screen":"exhausted"})
        self.assertEqual((result["status"], result["remaining_attempts"], result["remaining_attempts_source"], result["idle_squads"]),
                         ("exhausted", 0, "screen_ocr", 1))
        row = self.state("adv-009")
        self.assertEqual((row["status"], row["remaining_attempts"]), ("exhausted", 0))
        self.assertEqual(row["details"]["last_claimed_estimate"]["after_status"], "exhausted")
        again = self.store.mark_adventure_claimed("adv-009", observed_remaining_attempts=0)
        self.assertFalse(again["changed"])
        self.assertEqual(int(self.store.get_meta("idle_squads")), 1)

    def test_scan_observation_updates_stale_zero_and_already_available_reconcile_can_fix_it(self):
        with self.store._conn() as c:
            c.execute("UPDATE adventure_states SET status='available',remaining_attempts=0 WHERE item_id='adv-039'")
        saved = self.store.apply_adventure_scan([{"item_id": "adv-039", "status": "available", "remaining_attempts": 1,
                                                   "confidence": 0.99, "evidence": {"remaining_attempts_ocr": {"value": 1}}}],
                                                idle_squads=4, source="vision_scan")
        self.assertIn({"item_id": "adv-039", "from": "available", "to": "available", "attempts": [0, 1]}, saved["changed"])
        self.assertEqual(self.state()["remaining_attempts"], 1)
        # 预测到期对账时旧DB是available0，实屏已恢复且读1：允许校正次数，但不重复释放小队。
        with self.store._conn() as c:
            c.execute("UPDATE adventure_states SET status='available',remaining_attempts=0 WHERE item_id='adv-039'")
        idle_before = self.store.get_meta("idle_squads")
        fixed = self.store.mark_adventure_claimed("adv-039", source="claim_reconciled", observed_remaining_attempts=1)
        self.assertTrue(fixed["changed"])
        self.assertEqual((fixed["remaining_attempts"], fixed["remaining_attempts_source"]), (1, "screen_ocr"))
        self.assertEqual(self.store.get_meta("idle_squads"), idle_before)
        again = self.store.mark_adventure_claimed("adv-039", source="claim_reconciled", observed_remaining_attempts=1)
        self.assertFalse(again["changed"])

    def test_stale_plan_run_is_closed_by_real_state_and_plan_save_accepts_remaining_attempt(self):
        # 复现用户组合：本地显示可开始余1，但昨晚派出的run还是exploring。
        plan = self.svc.adventure_plan_save([{"item_id": "adv-039", "priority": 1}])
        step = plan["steps"][0]
        self.store.mark_exploration_started("adv-039")
        run = self.store.create_adventure_run(plan_id=plan["id"], step_id=step["id"], item_id="adv-039",
                                              started_at="2026-12-17T23:33:14+08:00", duration_seconds=28800)
        self.assertEqual(len(self.store.active_adventure_runs()), 1)
        # 玩家在游戏里手动领取：真实状态已available余1；旧run没有自动回写。
        local = self.store.mark_adventure_claimed("adv-039", source="claim_verified", observed_remaining_attempts=1)
        self.assertEqual(local["remaining_attempts"], 1)
        self.assertEqual(len(self.store.active_adventure_runs()), 1, "这是本次对账前的残留问题")
        # 从规划器再次保存时先对账，再校验：同一株剩余的1次必须可用，不能被旧run扣成0。
        saved = self.svc.adventure_plan_save([{"item_id": "adv-039", "priority": 1}])
        self.assertEqual([(x["item_id"], x["state"]) for x in saved["steps"]],
                         [("adv-039", "done"), ("adv-039", "planned")])
        self.assertEqual(self.store.active_adventure_runs(), [])
        old = next(r for r in self.store.list_adventure_runs() if r["id"] == run["id"])
        self.assertEqual(old["status"], "reconciled")
        self.assertEqual(old["details"]["reconciled_from_screen"]["state_status"], "available")
        self.assertEqual(old["details"]["reconciled_from_screen"]["screen_remaining_attempts"], 1)
        # 旧计划被本次保存复用为同一planning计划里唯一的planned新步骤；原active步骤已释放为done。
        self.assertEqual(saved["id"], plan["id"])
        with self.store._conn() as c:
            old_step = c.execute("SELECT state,run_id FROM adventure_plan_steps WHERE id=?", (step["id"],)).fetchone()
        self.assertEqual((old_step["state"], old_step["run_id"]), ("done", run["id"]))

    def test_reconcile_only_closes_definite_states_not_genuine_exploring(self):
        plan = self.svc.adventure_plan_save([{"item_id": "adv-039", "priority": 1}])
        step = plan["steps"][0]
        self.store.mark_exploration_started("adv-039")
        run = self.store.create_adventure_run(plan_id=plan["id"], step_id=step["id"], item_id="adv-039",
                                              started_at="2026-12-17T23:33:14+08:00", duration_seconds=28800)
        self.assertEqual(self.store.reconcile_adventure_runs(), [])
        self.assertEqual([r["id"] for r in self.store.active_adventure_runs()], [run["id"]])
        self.assertEqual(self.store.adventure_state_map()["adv-039"]["status"], "exploring")


if __name__ == "__main__":
    unittest.main()
