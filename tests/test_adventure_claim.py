from __future__ import annotations

import copy
import json
import os
import types
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from pvz2.adventure.reward_claim import build_claim_plan, claim_button, claim_completed_item
from pvz2.framework.store import Store
from pvz2.app import AppService
from pvz2.framework.runtime import TaskRuntime
from pvz2.context import Context
from pvz2.vision import Matcher, load_rgb, rgb_to_gray

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REF = os.path.join(ROOT, "refs")
CN = timezone(timedelta(hours=8))


class ClaimPredictionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "data", "adventure_catalog.json"), encoding="utf-8") as f:
            cls.catalog = json.load(f)

    def states(self):
        out = {}
        for it in self.catalog["items"]:
            out[it["id"]] = {"status": it["initial"]["status"], "remaining_attempts": it["initial"].get("attempts"),
                             "observed_at": "2026-12-16T20:27:47+08:00", "source": "baseline", "details": {}}
        for iid, at in [("adv-006", "2026-12-16T21:03:19+08:00"), ("adv-010", "2026-12-16T21:03:33+08:00"),
                        ("adv-023", "2026-12-16T21:03:53+08:00")]:
            out[iid].update(status="exploring", source="executor_after_start",
                            details={"started_estimate": {"at": at}})
        # 旧记录丢失 started_estimate，但任务35a856de11df的成功结果仍证明它由系统20:25:12左右启动。
        out["adv-002"].update(status="exploring", remaining_attempts=3, observed_at="2026-12-16T20:27:47+08:00")
        return out

    def tasks(self):
        return [
            {"id": "35a856de11df", "feature": "adventure", "action": "explore", "status": "succeeded",
             "created_at": "2026-12-16T20:24:47+08:00", "finished_at": "2026-12-16T20:25:12+08:00",
             "result": {"started": ["adv-002"]}},
            {"id": "f828130108a5", "feature": "adventure", "action": "explore", "status": "succeeded",
             "created_at": "2026-12-16T21:02:54+08:00", "finished_at": "2026-12-16T21:03:53+08:00",
             "result": {"started": ["adv-006", "adv-010", "adv-023"]}},
            {"id": "later-task", "feature": "coinfarm", "action": "run", "status": "succeeded",
             "created_at": "2026-12-16T23:37:47+08:00", "finished_at": "2026-12-16T23:37:47+08:00", "result": {}},
        ]

    def test_real_ledger_predicts_exactly_two_due_and_two_waiting(self):
        now = datetime(2026, 12, 16, 23, 49, tzinfo=CN)
        plan = build_claim_plan(self.states(), self.catalog, self.tasks(), now)
        self.assertFalse(plan["fallback_required"], plan["fallback_reasons"])
        self.assertEqual([r["item_id"] for r in plan["due_candidates"]], ["adv-002", "adv-006"])
        self.assertEqual([r["item_id"] for r in plan["upcoming"]], ["adv-010", "adv-023"])
        byid = {r["item_id"]: r for r in plan["items"]}
        self.assertEqual(byid["adv-002"]["provenance"], "explore_task_result")
        self.assertEqual(byid["adv-006"]["provenance"], "started_estimate")
        self.assertEqual(byid["adv-002"]["expected_ready_at"], "2026-12-16T22:25:12+08:00")
        self.assertEqual(byid["adv-006"]["expected_ready_at"], "2026-12-16T23:03:19+08:00")
        self.assertEqual(byid["adv-010"]["expected_ready_at"], "2026-12-17T01:03:33+08:00")
        self.assertEqual(byid["adv-023"]["expected_ready_at"], "2026-12-17T05:03:53+08:00")
        self.assertEqual(byid["adv-010"]["seconds_remaining"], 4473)
        self.assertEqual(byid["adv-023"]["seconds_remaining"], 18893)
        self.assertTrue(all(r["origin"] == "system" for r in byid.values()))

    def test_timer_boundary_is_exact_and_completed_row_always_candidate(self):
        states = self.states()
        t = datetime(2026, 12, 16, 23, 3, 18, tzinfo=CN)
        p = build_claim_plan(states, self.catalog, self.tasks(), t)
        byid = {r["item_id"]: r for r in p["items"]}
        self.assertFalse(byid["adv-006"]["predicted_due"])
        self.assertEqual(byid["adv-006"]["seconds_remaining"], 1)
        self.assertEqual([r["item_id"] for r in p["due_candidates"]], ["adv-002"])
        t = datetime(2026, 12, 16, 23, 3, 19, tzinfo=CN)
        p = build_claim_plan(states, self.catalog, self.tasks(), t)
        self.assertEqual([r["item_id"] for r in p["due_candidates"]], ["adv-002", "adv-006"])
        states["adv-005"].update(status="completed", details={})
        p = build_claim_plan(states, self.catalog, self.tasks(), t)
        self.assertIn("adv-005", [r["item_id"] for r in p["due_candidates"]])
        self.assertEqual(next(r for r in p["items"] if r["item_id"] == "adv-005")["prediction"], "completed_on_screen")

    def test_unknown_origin_forces_fallback_instead_of_guessing_from_timer(self):
        states = self.states()
        tasks = [t for t in self.tasks() if t["id"] != "f828130108a5"]
        # adv006/010/023 的 started_estimate 只能由本系统写，仍可信；彻底移除后模拟外部启动。
        for iid in ("adv-006", "adv-010", "adv-023"):
            states[iid]["details"] = {}
        plan = build_claim_plan(states, self.catalog, tasks, datetime(2026, 12, 16, 23, 49, tzinfo=CN))
        self.assertTrue(plan["fallback_required"])
        self.assertEqual(len(plan["fallback_reasons"]), 3)
        self.assertEqual([r["item_id"] for r in plan["due_candidates"]], ["adv-002"])
        ext = next(r for r in plan["items"] if r["item_id"] == "adv-006")
        self.assertEqual(ext["origin"], "external_or_unknown")
        self.assertFalse(ext["predicted_due"])
        self.assertTrue(ext["needs_scan"])
        self.assertEqual(ext["prediction"], "unknown_origin_possibly_due")

    def test_started_estimate_is_system_provenance_even_without_task_list(self):
        plan = build_claim_plan(self.states(), self.catalog, [], datetime(2026, 12, 16, 23, 49, tzinfo=CN))
        self.assertTrue(plan["fallback_required"])  # only adv-002 lacks started_estimate
        byid = {r["item_id"]: r for r in plan["items"]}
        self.assertEqual(byid["adv-006"]["origin"], "system")
        self.assertEqual(byid["adv-002"]["origin"], "external_or_unknown")


class ClaimVisionAndExecutorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "data", "adventure_catalog.json"), encoding="utf-8") as f:
            cls.catalog = json.load(f)

    def test_purple_complete_button_detected_only_on_modal(self):
        modal = load_rgb(os.path.join(REF, "adventure_claim_complete_panel.png"))
        got = claim_button(modal)
        self.assertIsNotNone(got)
        self.assertAlmostEqual(got["x"], 953.8, delta=2)
        self.assertAlmostEqual(got["y"], 916.4, delta=2)
        self.assertEqual(got["bbox"], [849, 888, 215, 64])
        for name in ("adventure_claim_after_0_1.0s.png", "adventure_claim_panel_initial.png"):
            self.assertIsNone(claim_button(load_rgb(os.path.join(REF, name))), name)
        # 发布版只带 refs 夹具；此帧与历史 logs/shots/20261216_235105_adv_claim_panel_initial.png 完全相同(hash一致)。
        initial = load_rgb(os.path.join(REF, "adventure_claim_panel_initial.png"))
        self.assertIsNone(claim_button(initial))

    def test_claim_clicks_only_banner_then_purple_complete_and_verifies_list(self):
        completed_list = load_rgb(os.path.join(REF, "adventure_claim_panel_initial.png"))
        modal = load_rgb(os.path.join(REF, "adventure_claim_complete_panel.png"))
        after_list = load_rgb(os.path.join(REF, "adventure_claim_after_0_1.0s.png"))
        stage = {"v": "banner"}
        case = self

        class FakeUI:
            def __init__(self):
                self.taps = []
                self.guards = []

            def select_tab(self, tab):
                self.tab = tab

            def list_top(self):
                pass

            def list_bottom(self):
                pass

            def frame(self):
                return {"banner": completed_list, "modal": modal, "after": after_list}[stage["v"]]

            def tap(self, x, y, why, check_guard=True):
                self.taps.append((x, y, why))
                self.guards.append(check_guard)
                if stage["v"] == "banner":
                    case.assertEqual((round(x), round(y)), (1040, 615))
                    stage["v"] = "modal"
                elif stage["v"] == "modal":
                    case.assertEqual((round(x), round(y)), (954, 916))
                    case.assertIn("不看广告", why)
                    stage["v"] = "after"
                return True

        class FakeCtx:
            matcher = None
            threshold = 0.75

            def save_shot(self, tag):
                return tag + ".png"

        ui = FakeUI()
        rows = {
            "banner": types.SimpleNamespace(slot=1, status="completed",
                                             evidence={"template": "adv_done", "x": 1040.0, "y": 615.0}),
            "after": types.SimpleNamespace(slot=1, status="available"),
        }

        def fake_parse(rgb, matcher, threshold):
            key = "after" if rgb is after_list else "banner"
            return types.SimpleNamespace(rows=[types.SimpleNamespace(status="available", slot=0), rows[key],
                                                types.SimpleNamespace(status="available", slot=2)])

        with mock.patch("pvz2.adventure.reward_claim.parse_page", side_effect=fake_parse), \
                mock.patch("pvz2.adventure.reward_claim.time.sleep"):
            out = claim_completed_item(FakeCtx(), ui, self.catalog, "adv-002")
        self.assertEqual(out["outcome"], "claimed")
        self.assertTrue(out["clicked"])
        self.assertFalse(out["ad_watched"])
        self.assertEqual(out["status_after"], "available")
        self.assertEqual(len(ui.taps), 2)
        self.assertIn("完成探险", ui.taps[1][2])
        self.assertIn("不看广告", ui.taps[1][2])
        self.assertEqual(stage["v"], "after")

    def test_predicted_due_but_screen_available_does_not_click(self):
        rgb = load_rgb(os.path.join(REF, "adventure_claim_after_0_1.0s.png"))
        ui = types.SimpleNamespace(select_tab=lambda t: None, list_top=lambda: None, list_bottom=lambda: None,
                                   frame=lambda: rgb, tap=lambda *a, **k: self.fail("must not click"))
        with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        matcher = Matcher(os.path.join(ROOT, "assets", "templates"), cfg["templates"])
        ctx = types.SimpleNamespace(matcher=matcher, threshold=0.75, save_shot=lambda tag: tag)
        out = claim_completed_item(ctx, ui, self.catalog, "adv-002")
        self.assertEqual(out["outcome"], "already_available")
        self.assertFalse(out["clicked"])

    def test_final_claim_turns_row_to_exhausted_and_is_accepted_as_success(self):
        """2026-12-19真实故障：闪电芦苇最后一次领奖后变“探险次数耗尽”，旧逻辑误报失败。"""
        with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        matcher = Matcher(os.path.join(ROOT, "assets", "templates"), cfg["templates"])
        def actual(name):
            return load_rgb(os.path.join(REF, "adventure", name))
        frames = {
            "banner": actual("20261219_221205_adv_claim_adv-009_completed_banner.png"),
            "modal": actual("20261219_221206_adv_claim_adv-009_modal.png"),
            "after": actual("20261219_221217_adv_claim_adv-009_not_verified.png"),
        }
        stage = {"v": "banner"}
        case = self
        class FakeUI:
            def __init__(self):
                self.taps = []
                self.guards = []
            def select_tab(self, tab):
                pass
            def list_top(self):
                pass
            def list_bottom(self):
                pass
            def frame(self):
                return frames[stage["v"]]
            def tap(self, x, y, why, check_guard=True):
                self.taps.append((x, y, why))
                self.guards.append(check_guard)
                if stage["v"] == "banner":
                    case.assertAlmostEqual(x, 1040, delta=2)
                    case.assertAlmostEqual(y, 855, delta=2)
                    stage["v"] = "modal"
                elif stage["v"] == "modal":
                    case.assertAlmostEqual(x, 954, delta=2)
                    case.assertAlmostEqual(y, 916, delta=2)
                    stage["v"] = "after"
                return True
        ctx = types.SimpleNamespace(matcher=matcher, threshold=0.75, save_shot=lambda tag: tag + ".png")
        ui = FakeUI()
        with mock.patch("pvz2.adventure.reward_claim.time.sleep"):
            out = claim_completed_item(ctx, ui, self.catalog, "adv-009")
        self.assertEqual(out["outcome"], "claimed")
        self.assertEqual(out["status_after"], "exhausted")
        self.assertEqual(out["observed_remaining_attempts"], 0)
        self.assertTrue(out["clicked"])
        self.assertFalse(out["ad_watched"])
        self.assertEqual(len(ui.taps), 2, "只点完成横幅与紫色【完成探险】，结束后不应再点次数+或其他控件")
        self.assertEqual(ui.guards, [True, False], "完成按钮已由紫色形状严格验证，点击时显式豁免旧矩形黑名单")
        self.assertEqual(stage["v"], "after")

    def test_unexpected_discovery_layout_detects_moved_purple_complete_button(self):
        with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        modal = load_rgb(os.path.join(REF, "adventure", "20261219_222301_adv_claim_adv-023_modal_not_detected.png"))
        got = claim_button(modal)
        self.assertIsNotNone(got, "带绿色意外发现按钮的新布局，紫色完成探险移到右下仍必须识别")
        self.assertAlmostEqual(got["x"], 1162.6, delta=1.0)
        self.assertAlmostEqual(got["y"], 853.4, delta=1.0)
        self.assertEqual((got["width"], got["height"]), (215, 64))
        # 旧按钮仍正确，原始列表横幅/领取后面板不误识别。
        old = claim_button(load_rgb(os.path.join(REF, "adventure", "20261219_221206_adv_claim_adv-009_modal.png")))
        self.assertAlmostEqual(old["x"], 953.8, delta=1.0)
        self.assertIsNone(claim_button(load_rgb(os.path.join(REF, "adventure", "20261219_222256_adv_claim_adv-023_completed_banner.png"))))
        # 证明旧安全矩形会挡住新坐标，而严格检测后的显式豁免只放行这个真实按钮。
        ctx = object.__new__(Context)
        ctx.cfg = cfg
        ctx.matcher = Matcher(os.path.join(ROOT, "assets", "templates"), cfg["templates"])
        ctx.threshold = 0.75
        ctx.blocklist = cfg["safety"]["blocklist"]
        ctx.coords = cfg["coords"]
        ctx.dry_run = False
        ctx.log = lambda *a, **k: None
        ctx.clicks = 0
        ctx.refusals = []
        ctx._gray = rgb_to_gray(modal)
        tapped = []
        ctx.adb = types.SimpleNamespace(tap=lambda x, y: tapped.append((x, y)))
        ctx.find_ok = lambda name: ctx.matcher.match(ctx._gray, name)[0] >= ctx.threshold
        self.assertFalse(ctx.tap_xy(got["x"], got["y"], "新旧坐标检查", check_guard=True))
        self.assertEqual(tapped, [])
        self.assertTrue(ctx.tap_xy(got["x"], got["y"], "已严格识别的紫色完成探险", check_guard=False))
        self.assertEqual(tapped, [(1162, 853)])

    def test_predicted_due_row_already_exhausted_reconciles_without_click(self):
        with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        matcher = Matcher(os.path.join(ROOT, "assets", "templates"), cfg["templates"])
        rgb = load_rgb(os.path.join(REF, "adventure", "20261219_221217_adv_claim_adv-009_not_verified.png"))
        ui = types.SimpleNamespace(select_tab=lambda t: None, list_top=lambda: None, list_bottom=lambda: None,
                                   frame=lambda: rgb, tap=lambda *a, **k: self.fail("耗尽终态不能再点击"))
        ctx = types.SimpleNamespace(matcher=matcher, threshold=0.75, save_shot=lambda tag: tag + ".png")
        out = claim_completed_item(ctx, ui, self.catalog, "adv-009")
        self.assertEqual(out["outcome"], "already_exhausted")
        self.assertFalse(out["clicked"])
        self.assertEqual(out["observed_status"], "exhausted")
        self.assertEqual(out["observed_remaining_attempts"], 0)


class ClaimStatePersistenceTest(unittest.TestCase):
    def setUp(self):
        self.tmp_root = os.path.join(os.path.dirname(__file__), ".tmp")
        os.makedirs(self.tmp_root, exist_ok=True)
        import uuid
        self.path = os.path.join(self.tmp_root, "claim-" + uuid.uuid4().hex + ".db")
        self.store = Store(self.path)

    def tearDown(self):
        try:
            os.remove(self.path)
        except OSError:
            pass

    def test_claim_writeback_decrements_attempts_frees_squad_and_is_idempotent(self):
        before = self.store.adventure_state_map()["adv-006"]
        self.assertEqual((before["status"], before["remaining_attempts"]), ("available", 2))
        self.assertEqual(self.store.get_meta("idle_squads"), "4")
        started = self.store.mark_exploration_started("adv-006")
        self.assertEqual((started["status"], started["remaining_attempts"], started["idle_squads"]), ("exploring", 2, 3))
        # 全量扫描不能抹掉用于预测的 started_estimate。
        self.store.apply_adventure_scan([{"item_id": "adv-006", "status": "exploring", "slot": 2, "confidence": .99, "evidence": {}}])
        saved = self.store.adventure_state_map()["adv-006"]
        self.assertIn("started_estimate", saved["details"])
        self.assertTrue(saved["details"]["started_estimate"]["at"])
        rec = self.store.mark_adventure_claimed("adv-006", evidence={"unit": True})
        self.assertTrue(rec["changed"])
        self.assertEqual((rec["status"], rec["remaining_attempts"], rec["idle_squads"]), ("available", 1, 4))
        after = self.store.adventure_state_map()["adv-006"]
        self.assertEqual((after["status"], after["remaining_attempts"]), ("available", 1))
        self.assertEqual(self.store.get_meta("idle_squads"), "4")
        again = self.store.mark_adventure_claimed("adv-006")
        self.assertFalse(again["changed"])
        self.assertEqual(self.store.adventure_state_map()["adv-006"]["remaining_attempts"], 1)
        self.assertEqual(self.store.get_meta("idle_squads"), "4")


class ClaimTaskHandlerTest(unittest.TestCase):
    def test_claim_task_persists_real_claim_result_and_writes_back_state(self):
        import uuid
        tmp_root = os.path.join(os.path.dirname(__file__), ".tmp")
        os.makedirs(tmp_root, exist_ok=True)
        db = os.path.join(tmp_root, "claim-handler-" + uuid.uuid4().hex + ".db")
        self.addCleanup(lambda: os.remove(db) if os.path.exists(db) else None)
        svc = AppService(db_path=db, start_worker=False, logger=lambda m: None)
        self.addCleanup(svc.close)
        # 模拟此前扫描已看到 adv-006 completed（列表“探险完成”横幅）。
        with svc.store._conn() as c:
            c.execute("UPDATE adventure_states SET status='completed',remaining_attempts=3,source='test_completed' WHERE item_id='adv-006'")
            c.execute("UPDATE app_state SET value='3' WHERE key='idle_squads'")
        task = svc.store.create_task("adventure", "claim", {})
        rt = TaskRuntime(svc.store, task, logger=lambda m: None)
        calls = []
        class FakeUI:
            def __init__(self, ctx):
                self.ctx = ctx
            def ensure_open(self):
                calls.append("ensure_open")
                return True
            def close_after_task(self):
                calls.append("close_after_task")
                return {"closed": True, "verified": True, "reason": "confirmed_left_adventure_panel",
                        "home_ready": True, "clicked": [1593, 134], "method": "warm_gold_close_control"}
        class FakeCtx:
            def ensure_device(self):
                calls.append("ensure_device")
        svc._make_ctx = lambda rt: FakeCtx()

        def fake_claim(ctx, ui, catalog, item_id, rt=None):
            calls.append(("claim", item_id))
            return {"item_id": item_id, "title": "海盗港湾-第10天", "outcome": "claimed", "clicked": True,
                    "button": {"x": 953.8, "y": 916.4}, "ad_watched": False, "status_after": "available"}

        with mock.patch("pvz2.app.AdventureUI", FakeUI), \
                mock.patch("pvz2.adventure.reward_claim.claim_completed_item", side_effect=fake_claim):
            result = svc._run_adventure_claim(task, rt)
        self.assertEqual(result["claimed_ids"], ["adv-006"])
        self.assertEqual(result["reconciled_ids"], [])
        self.assertFalse(result["ad_watched"])
        self.assertEqual(result["claimed"][0]["button"], {"x": 953.8, "y": 916.4})
        self.assertEqual(calls, ["ensure_device", "ensure_open", ("claim", "adv-006"), "close_after_task"])
        state = svc.store.adventure_state_map()["adv-006"]
        self.assertEqual((state["status"], state["remaining_attempts"]), ("available", 2))
        self.assertEqual(svc.store.get_meta("idle_squads"), "4")
        run = svc.store.latest_adventure_claim()
        self.assertEqual((run["task_id"], run["status"], run["claimed_count"], run["reconciled_count"]),
                         (task["id"], "completed", 1, 0))
        self.assertEqual(run["data"]["claimed_ids"], ["adv-006"])
        self.assertTrue(run["data"]["screen_cleanup"]["closed"])
        self.assertTrue(run["data"]["screen_cleanup"]["verified"])
        self.assertEqual(svc.overview()["adventure"]["reward_claim"]["due_count"], 0)


if __name__ == "__main__":
    unittest.main()
