from __future__ import annotations

import json
import os
import re
import time
import types
import unittest
from unittest import mock

from pvz2.coinfarm.controller import CoinfarmController, plan_galaxy_route
from pvz2.coinfarm.vision import CoinfarmVision, CounterReading
from pvz2.vision import load_rgb

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REF = os.path.join(ROOT, "refs", "coinfarm")


def ref(name):
    return load_rgb(os.path.join(REF, name))


class CoinfarmVisionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
            cls.cfg = json.load(f)
        cls.v = CoinfarmVision()

    def test_fifteen_unique_cells_cover_left_three_columns_and_fast_burst_constants(self):
        cells = self.cfg["coinfarm"]["cells"]
        self.assertEqual(len(cells), 15)
        self.assertEqual(len({tuple(c) for c in cells}), 15)
        self.assertEqual({x for x, _ in cells}, {705, 844, 982})
        self.assertEqual(len({y for _, y in cells}), 5)
        # 三列同步速种：按配置均匀间隔；正式路径不再逐株等OCR。
        self.assertEqual(self.cfg["coinfarm"]["plant_sun_cost"], 65)
        self.assertEqual(self.cfg["coinfarm"]["burst_expected_plants"], 15)
        self.assertEqual(self.cfg["coinfarm"]["tap_gap_seconds"], 0.052)
        self.assertEqual(self.cfg["coinfarm"]["round_yield_cap"], 5000)
        self.assertEqual(self.cfg["coinfarm"]["round_timeout_seconds"], 60.0)
        self.assertGreaterEqual(self.cfg["coinfarm"]["stable_samples"], 2)
        self.assertGreaterEqual(self.cfg["coinfarm"]["max_golden_trigger_retries"], 1)
        sweep = self.cfg["coinfarm"]["sweep"]
        self.assertLessEqual(sweep["x_left"], min(x for x, _ in cells))
        self.assertGreaterEqual(sweep["x_right"], max(x for x, _ in cells) + 200)

    def test_verified_planting_visual_signals_on_real_frames(self):
        v = self.v
        before = ref("verified_plant_before.png")
        selected = ref("verified_card_selected.png")
        one = ref("verified_one_plant.png")
        two = ref("verified_two_plants.png")
        ten = ref("verified_ten_plants.png")
        self.assertEqual(v.read_sun(before).value, 2500)
        self.assertEqual(v.read_sun(selected).value, 2500)
        self.assertEqual(v.read_sun(one).value, 2435)
        self.assertEqual(v.read_sun(two).value, 2370)
        self.assertEqual(v.read_sun(ten).value, 1850)
        self.assertFalse(v.imitater_selected(before)[0])
        self.assertTrue(v.imitater_selected(selected)[0])
        self.assertFalse(v.imitater_selected(one)[0], "落点后卡槽取消选中")
        self.assertEqual(v.plant_occupancy(before)["occupied_count"], 0)
        self.assertEqual(v.plant_occupancy(one)["occupied"], [0])
        self.assertEqual(v.plant_occupancy(two)["occupied"], [0, 1])
        self.assertEqual(v.plant_occupancy(ten)["occupied"], list(range(10)))
        self.assertTrue(v.has_start_wave_button(ten))
        self.assertFalse(v.has_start_wave_button(ref("verified_golden_gain_round01.png")))

    def test_rapid_three_column_gold_frame_has_at_least_eight_active_plants(self):
        cells = [tuple(c) for c in self.cfg["coinfarm"]["cells"]]
        rgb = ref("rapid_threecol_g018_gold.png")
        got = self.v.plant_occupancy(rgb, cells=cells, threshold=self.cfg["coinfarm"]["golden_visual_min_pixels"])
        self.assertEqual(got["occupied_count"], 14, "18ms标定帧实测14/15株橙色，该标定轮金币+5000")
        self.assertGreaterEqual(got["occupied_count"], 8)
        self.assertTrue({2, 5, 8, 11, 14}.issubset(set(got["occupied"])), "第三列五株全部有橙色产出")

    def test_continue_prompt_requires_real_panel_not_just_purple_icon(self):
        self.assertTrue(self.v.has_continue_prompt(ref("p2_prompt.png")))
        self.assertFalse(self.v.has_continue_prompt(ref("p2_chooser.png")))
        self.assertFalse(self.v.has_continue_prompt(ref("57_seed_scroll_12.png")))
        self.assertFalse(self.v.has_continue_prompt(ref("verified_ten_plants.png")))

    def test_real_flow_anchors(self):
        v = self.v
        self.assertGreater(v.match(ref("p2_chooser.png"), "ready_banner")[0], 0)
        self.assertTrue(v.has_chooser(ref("p2_chooser.png")))
        self.assertFalse(v.has_chooser(ref("20_setup_ready.png")))
        self.assertTrue(v.is_ready_banner(ref("20_setup_ready.png"))[0])
        self.assertTrue(v.is_ready_banner(ref("24_setup_attempt3.png"))[0])
        self.assertFalse(v.is_ready_banner(ref("burst2_after_0_01.4.png"))[0])
        self.assertTrue(v.has_continue_prompt(ref("p2_prompt.png")))
        self.assertTrue(v.has_pause_menu(ref("p2_paused.png")))
        self.assertFalse(v.has_pause_menu(ref("20_setup_ready.png")))
        self.assertTrue(v.has_exit_confirm(ref("p2_after_return_t4.png")))
        self.assertTrue(v.has_level_panel(ref("p2_levelpanel.png")))
        self.assertTrue(v.has_chooser(ref("43_cleared_stable.png")))
        self.assertFalse(v.has_chooser(ref("31_map_current.png")))
        # 旧卡组、新自动重选卡组都必须识别为可种植；种下后横幅消失不能误判。
        self.assertTrue(v.is_ready_banner(ref("79_new_deck_ready.png"))[0])
        self.assertFalse(v.is_ready_banner(ref("burst2_after_0_01.4.png"))[0])

    def test_real_deck_matches_three_required_cards(self):
        scores = self.v.deck_scores(ref("p2_chooser.png"))
        self.assertTrue(all(x >= 0.99 for x in scores.values()), scores)
        self.assertEqual(set(scores), {"original_sunflower", "imitater_sunflower", "white_radish"})

    def test_20261217_radish_already_selected_stable_scores_high(self):
        """实机误报现场：任务日志曾读到-0.009，但正确选中后的稳定截图白萝卜=0.960。"""
        rgb = ref("20261217_radish_selected_stable.png")
        scores = self.v.deck_scores(rgb)
        self.assertEqual(self.v.deck_filled_count(rgb), 3)
        self.assertGreater(scores["original_sunflower"], 0.99)
        self.assertGreater(scores["imitater_sunflower"], 0.86)
        self.assertGreaterEqual(scores["white_radish"], 0.95)

    def test_map_node18_and_kungfu_galaxy_anchor(self):
        score, center = self.v.map_node18(ref("31_map_current.png"))
        self.assertGreater(score, 0.99)
        self.assertTrue(967 <= center[0] <= 970 and 615 <= center[1] <= 620, center)
        self.assertLess(self.v.map_node18(ref("p2_chooser.png"))[0], 0.5)
        score, center = self.v.galaxy_kungfu(ref("gal_slow_step7.png"))
        self.assertGreater(score, 0.99)
        self.assertTrue(abs(center[0] - 965) <= 2 and abs(center[1] - 547) <= 2, center)
        for other in ("01_galaxy.png", "02_galaxy_swipe_right1.png", "gal_slow_step3.png", "gal_slow_step6.png"):
            self.assertLess(self.v.galaxy_kungfu(ref(other))[0], 0.4, other)

    def test_full_18_world_catalog_and_green_dot_indices(self):
        order = self.cfg["coinfarm"]["galaxy_order"]
        self.assertEqual(len(order), 18)
        self.assertEqual(order, [
            "神秘埃及", "海盗港湾", "狂野西部", "功夫世界", "未来世界", "黑暗时代", "巨浪沙滩",
            "冰河世界", "天空之城", "失落之城", "摇滚年代", "恐龙危机", "摩登世界", "蒸汽时代",
            "复兴时代", "平安时代", "海底世界", "月球基地",
        ])
        self.assertEqual(order[self.cfg["coinfarm"]["galaxy_target_index"]], "功夫世界")
        actual = {
            "gal_wrap_probe.png": (0, "神秘埃及"), "gal_full_index00.png": (1, "海盗港湾"),
            "gal_slow_step7.png": (3, "功夫世界"), "41_galaxy_from_initial.png": (10, "摇滚年代"),
            "gal_full_index16.png": (17, "月球基地"),
        }
        for name, (idx, world) in actual.items():
            rgb = ref(name)
            got_idx, dot_x = self.v.galaxy_index(rgb)
            self.assertEqual(got_idx, idx, (name, dot_x))
            self.assertEqual(order[got_idx], world)
            self.assertAlmostEqual(dot_x, 595.6 + 45.03 * idx, delta=1.6)
        # 地图/选植物/暂停/准备等页面不能被误判成星系指示点。
        for name in ("31_map_current.png", "43_cleared_stable.png", "76_deck_filled_new.png",
                     "p2_paused.png", "20_setup_ready.png"):
            self.assertIsNone(self.v.galaxy_index(ref(name))[0], name)

    def test_scroll_grid_finds_exact_three_seed_types(self):
        top_none = self.v.find_seed_card(ref("45_seed_top.png"), "original")
        self.assertLess(top_none[0], 0.5)
        for name, frame, threshold, center in [
            ("original", "59_seed_scroll_14.png", 0.95, (831, 776)),
            ("imitater", "48_seed_scroll_03.png", 0.98, (472, 876)),
            ("radish", "70_radish_ready_to_click.png", 0.90, (292, 815)),
        ]:
            score, got_center, box = self.v.find_seed_card(ref(frame), name)
            self.assertGreaterEqual(score, threshold, (name, score))
            self.assertLessEqual(abs(got_center[0] - center[0]), 2, (name, got_center))
            self.assertLessEqual(abs(got_center[1] - center[1]), 4, (name, got_center))
            self.assertGreaterEqual(box["top"], 590)
            self.assertLessEqual(box["top"] + box["height"], 940)
        # 三个模板互不混淆：原始帧上只命中正确目标。
        self.assertLess(self.v.find_seed_card(ref("59_seed_scroll_14.png"), "imitater")[0], 0.7)
        self.assertLess(self.v.find_seed_card(ref("48_seed_scroll_03.png"), "original")[0], 0.6)
        # 识别模板已去掉右下角阶数/费用/禁用徽记区域：选中后植物本体仍能认出来，
        # 防止流程误重复点击由阶段控制（选完原始向日葵后只找变身茄子和白萝卜）。
        self.assertGreaterEqual(self.v.find_seed_card(ref("64_after_select_orig.png"), "original")[0], 0.95)

    def test_deck_slots_reject_grid_lookalikes_and_count_occupancy(self):
        self.assertEqual(self.v.deck_filled_count(ref("43_cleared_stable.png")), 0)
        # 2026-12-17：新主题下透明空槽透出背景花纹，旧std-only误计第4槽为1张。
        self.assertEqual(self.v.deck_filled_count(ref("20261217_cleared_background_texture.png")), 0)
        expected = {
            "64_after_select_orig.png": 1, "69_imitater_copied_stable.png": 2,
            "71_after_select_radish.png": 3, "72_fill_first_test.png": 4,
            "76_deck_filled_new.png": 8,
        }
        for name, want in expected.items():
            self.assertEqual(self.v.deck_filled_count(ref(name)), want, name)
        # 低对比度真实卡牌（旧std-only下槽6/7漏计）也必须按边缘密度正确算作已填。
        self.assertEqual(self.v.deck_filled_count(ref("p2_ready.png")), 8)
        empty = self.v.deck_scores(ref("43_cleared_stable.png"))
        self.assertTrue(all(score < 0.2 for score in empty.values()), empty)
        fresh = self.v.deck_scores(ref("76_deck_filled_new.png"))
        self.assertGreaterEqual(fresh["original_sunflower"], 0.98)
        self.assertGreaterEqual(fresh["imitater_sunflower"], 0.85)
        self.assertGreaterEqual(fresh["white_radish"], 0.95)

    def test_coin_counter_ocr_and_fingerprint(self):
        a = self.v.read_counter(ref("p2_sweep_1.png"))
        b = self.v.read_counter(ref("p2_sweep_2.png"))
        self.assertTrue(a.present and b.present)
        self.assertEqual((a.value, b.value), (302118, 302118))
        self.assertEqual(a.fingerprint, b.fingerprint)
        # 一轮完整扫屏后读数条淡出：不再有金币入账信号。
        for name in ("p2_sweep_3.png", "p2_sweep_4.png", "burst2_after_0_01.4.png"):
            r = self.v.read_counter(ref(name))
            self.assertFalse(r.present, name)
            self.assertIsNone(r.value, name)

    def test_map_and_collect_counter_have_same_real_amounts(self):
        values = {
            "00_start.png": 297618,
            "p2_back_map_confirmed.png": 302118,
            "31_map_current.png": 297618,
        }
        for name, want in values.items():
            r = self.v.read_map_balance(ref(name))
            self.assertTrue(r.present, name)
            self.assertEqual(r.value, want, (name, r))
        # 自动重开新卡组后余额首次进位到含4的324,118；补齐字形后计数器与地图顶部都准确。
        self.assertEqual(self.v.read_counter(ref("78_ocr_324118.png")).text, "324,118")
        self.assertEqual(self.v.read_map_balance(ref("80_map_324118.png")).value, 324118)
        self.assertEqual(sorted(self.v.digits), list("0123456789"))

    def test_map_balance_reads_eight_digit_amount_without_clipping_edges(self):
        rgb = load_rgb(os.path.join(ROOT, "tests", "fixtures", "coinfarm_map_balance_10956650.png"))
        r = self.v.read_map_balance(rgb)
        self.assertEqual((r.present, r.value, r.text), (True, 10_956_650, "10,956,650"))

    def test_galaxy_route_is_shortest_on_18_ring(self):
        self.assertEqual(plan_galaxy_route(10, 3)["direction"], "minus")
        r = plan_galaxy_route(10, 3)
        self.assertEqual(r["steps"], 7)
        self.assertEqual(r["indices"], list(range(10, 2, -1)))
        r = plan_galaxy_route(16, 3)
        self.assertEqual((r["direction"], r["steps"], r["indices"]), ("plus", 5, [16, 17, 0, 1, 2, 3]))
        self.assertEqual(plan_galaxy_route(0, 3)["indices"], [0, 1, 2, 3])
        self.assertEqual((plan_galaxy_route(3, 3)["steps"], plan_galaxy_route(3, 3)["indices"]), (0, [3]))
        lengths = [plan_galaxy_route(i, 3)["steps"] for i in range(18)]
        self.assertEqual(lengths, [min((i - 3) % 18, (3 - i) % 18) for i in range(18)])
        self.assertEqual(max(lengths), 9)
        for i in range(18):
            route = plan_galaxy_route(i, 3)
            self.assertEqual(len(route["indices"]), route["steps"] + 1)
            self.assertEqual(route["indices"][-1], 3)
            self.assertEqual(len(set(route["indices"])), route["steps"] + 1)


class FakeAdb:
    def __init__(self):
        self.calls = []

    def run(self, args, timeout=45):
        self.calls.append(args)
        return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")


class FakeCtx:
    def __init__(self):
        self.adb = FakeAdb()

    def log(self, message):
        pass

    def save_shot(self, tag):
        return tag + ".png"


class CoinfarmControllerLogicTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
            cls.cfg = json.load(f)

    def controller(self):
        return CoinfarmController(FakeCtx(), self.cfg, log=lambda *a, **k: None)

    def test_three_column_burst_is_one_fast_shell_sequence_then_start(self):
        c = self.controller()
        result = c._burst_and_trigger(1)
        self.assertEqual(result["target_plants"], 15)
        self.assertEqual(result["strategy"], "continuous_three_column_burst")
        self.assertEqual(result["sent_taps"], 31)
        gap = self.cfg["coinfarm"]["tap_gap_seconds"]
        self.assertEqual(result["tap_gap_seconds"], gap)
        self.assertIsNone(result["plants_observed"], "实际株数在开战确认帧核对")
        self.assertEqual(len(c.ctx.adb.calls), 1, "整批15株与开战只用一个ADB shell；不逐株截图/OCR")
        script = c.ctx.adb.calls[0][1]
        card = tuple(self.cfg["coinfarm"]["cards"]["imitater"])
        expected = []
        for pos in self.cfg["coinfarm"]["cells"]:
            expected += [card, tuple(pos)]
        expected.append(tuple(self.cfg["coinfarm"]["ui"]["start_wave"]))
        taps = [tuple(map(int, m)) for m in re.findall(r"input tap (\d+) (\d+)", script)]
        self.assertEqual(taps, expected)
        self.assertEqual(len(taps), 31)
        self.assertEqual(script.count(f"sleep {gap:g}"), 29, "30个输入之间使用相同间隔")
        self.assertTrue(script.endswith("input tap 1660 155"))
        self.assertEqual(script.count("input tap"), 31)
        self.assertNotIn("1838 1002", script)
        self.assertNotIn("read_sun", script)
        self.assertNotIn("sleep 0.025", script)

    def _disabled_legacy_per_cell_verification(self):
        """模拟真实闭环：每格落点扣65；前9株各自确认后，第10株落点60ms立即开战。"""
        c = self.controller()
        cells = [tuple(x) for x in self.cfg["coinfarm"]["cells"]]
        state = {"sun": 2500, "selected": False, "pending": None, "transformed": 0, "taps": []}

        class Vision:
            def read_sun(self, rgb):
                return CounterReading(True, state["sun"], str(state["sun"]), str(state["sun"]))

            def imitater_selected(self, rgb):
                return state["selected"], 3.6 if state["selected"] else -22.0

            def plant_occupancy(self, rgb, cells=None, threshold=1600):
                occupied = list(range(state["transformed"]))
                return {"occupied": occupied, "occupied_count": len(occupied), "pixel_counts": []}

            def has_start_wave_button(self, rgb):
                return not state.get("started", False)

        class Clock:
            now = 100.0

            @classmethod
            def monotonic(cls):
                return cls.now

            @classmethod
            def sleep(cls, seconds):
                cls.now += max(float(seconds), 0.001)

        def frame():
            Clock.now += 0.2  # 模拟截图耗时
            if state["pending"] is not None:
                remain, expected = state["pending"]
                if remain > 1:
                    state["sun"] = expected - 15  # 真实观察到的阳光滚动中间值
                    state["pending"] = (remain - 1, expected)
                else:
                    state["sun"] = expected
                    state["pending"] = None
                    state["transformed"] += 1
            return object()

        def tap(x, y, why=""):
            state["taps"].append((x, y))
            if (x, y) == tuple(self.cfg["coinfarm"]["cards"]["imitater"]):
                state["selected"] = True
            elif (x, y) in cells:
                assert state["selected"], "before placing, real card selection color was checked"
                state["selected"] = False
                target = state["sun"] - 65
                if (x, y) != cells[-1]:
                    state["pending"] = (2, target)
            elif (x, y) == tuple(self.cfg["coinfarm"]["ui"]["start_wave"]):
                state["started"] = True

        c.vision = Vision()
        c.frame = frame
        c._tap = tap

        def shell(script, timeout=40):
            state["catalyst_script"] = script
            delay = self.cfg["coinfarm"]["trigger_catalyst_delay_seconds"]
            self.assertEqual(script, f"input tap 844 875; sleep {delay}; input tap 1660 155")
            tap(844, 875)
            tap(1660, 155)
            return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

        c._shell = shell
        c.round_no = 1
        c.round_deadline = None
        with mock.patch("pvz2.coinfarm.controller.time", Clock):
            result = c._plant_verified_and_trigger(1)
        self.assertEqual(result["verified_plants"], 9)
        self.assertEqual(result["plants"], 9)
        self.assertTrue(result["minimum_required"] <= result["verified_plants"])
        self.assertTrue(result["catalyst_plant_tapped"])
        self.assertEqual(result["catalyst_delay_seconds"], self.cfg["coinfarm"]["trigger_catalyst_delay_seconds"])
        self.assertEqual(result["sun_before"], 2500)
        self.assertEqual(result["sun_after"], 1915)
        self.assertEqual(state["sun"], 1915, "第10株落点后在扣费确认前就开战，不能盲发第二批")
        self.assertEqual(result["pre_orange_count"] if "pre_orange_count" in result else result["transformed_plants_pre_trigger"], 9)
        # 前9株每株一次选卡+一次落点，第10株同样只点一次，随后唯一一次开战点击。
        self.assertEqual(state["taps"].count(tuple(self.cfg["coinfarm"]["cards"]["imitater"])), 10)
        self.assertEqual(sum(1 for xy in state["taps"] if xy in cells), 10)
        self.assertEqual(len(state["taps"]), 21)
        self.assertEqual(state["taps"].count(tuple(self.cfg["coinfarm"]["ui"]["start_wave"])), 1)
        for cell in cells:
            self.assertEqual(state["taps"].count(cell), 1)
        self.assertEqual(len(result["trigger_attempts"]), 1)
        self.assertEqual(result["trigger_attempts"][0]["button_still_present"], False)
        self.assertEqual(result["records"][-1]["role"], "transform_catalyst")
        self.assertTrue(all(r["verified"] for r in result["records"][:9]))
        self.assertNotIn((1838, 1002), state["taps"])

    def test_collect_waits_for_a_second_unchanged_or_vanished_sample(self):
        from pvz2.coinfarm.vision import CounterReading

        present_a = CounterReading(True, 302118, "302,118", "fp-a")
        present_b = CounterReading(True, 305118, "305,118", "fp-b")
        absent = CounterReading(False, None, "", "")
        cases = [
            ([present_a, present_a, present_a], 3, 302118),
            ([present_a, present_a, present_b, present_b, present_b], 5, 305118),
            ([present_a, absent, absent], 2, 302118),
            ([present_b, present_b, present_b], 3, 305118),
            ([absent, present_b, present_b, present_b], 4, 305118),
        ]
        for readings, expected_cycles, final in cases:
            with self.subTest(readings=[r.text or "absent" for r in readings]):
                c = self.controller()
                c._run_sweeps = lambda: (19, 3.5)
                c.frame = lambda: object()
                c._save = lambda tag, **kw: tag + ".png"
                it = iter(readings)
                c.vision = types.SimpleNamespace(read_counter=lambda rgb: next(it))
                with mock.patch("pvz2.coinfarm.controller.time.sleep", lambda _: None):
                    got = c._collect_until_stable(trigger_at=-1000.0, round_no=1)
                self.assertEqual(len(got["cycles"]), expected_cycles)
                self.assertEqual(got["final_value"], final)
                self.assertEqual(got["strokes"], 19 * expected_cycles)

    def test_collect_does_not_accept_early_wave_or_cycle_budget_exceeded(self):
        c = self.controller()
        c._run_sweeps = lambda: (19, 3.5)
        c.frame = lambda: object()
        c._save = lambda tag, **kw: tag + ".png"
        readings = [CounterReading(True, 420000 + i * 100, str(420000 + i * 100), f"fp-{i}") for i in range(20)]
        it = iter(readings)
        c.vision = types.SimpleNamespace(read_counter=lambda rgb: next(it))
        with mock.patch("pvz2.coinfarm.controller.time.sleep", lambda _: None):
            with self.assertRaises(Exception) as got:
                c._collect_until_stable(trigger_at=-1000.0, round_no=7)
        self.assertIn("金币读数尚未稳定", str(got.exception))
        # 接近60秒上限时不得再启动一个3.5秒的划屏周期。
        c.round_deadline = time.monotonic() + 4.0
        c._run_sweeps = mock.Mock(side_effect=AssertionError("budget too low must not sweep"))
        with self.assertRaises(Exception):
            c._collect_until_stable(trigger_at=-1000.0, round_no=7)
        c._run_sweeps.assert_not_called()

    def test_missed_golden_window_is_detected_after_first_sweep_for_safe_retry(self):
        from pvz2.coinfarm.controller import TriggerMissedError

        c = self.controller()
        c._run_sweeps = mock.Mock(return_value=(19, 3.5))
        c.frame = lambda: object()
        c._save = lambda tag, **kw: tag + ".png"
        absent = CounterReading(False, None, "", "")
        c.vision = types.SimpleNamespace(read_counter=lambda rgb: absent)
        with mock.patch("pvz2.coinfarm.controller.time.sleep", lambda _: None):
            with self.assertRaises(TriggerMissedError) as got:
                c._collect_until_stable(trigger_at=-1000.0, round_no=8, fail_fast_missed_trigger=True)
        self.assertEqual(c._run_sweeps.call_count, 1)
        self.assertIn("金色增产窗口漏中", str(got.exception))
        self.assertFalse(c.in_pause_menu)

    def test_rounds_range_is_checked_before_touching_game(self):
        for bad in (-1, 501, 1.5, "2", True):
            with self.assertRaises(Exception):
                self.controller().run(rounds=bad)

    def test_empty_deck_is_rebuilt_in_order_then_filled_to_eight(self):
        c = self.controller()
        events = []
        state = {"count": 0}
        c.vision = types.SimpleNamespace(
            deck_filled_count=lambda rgb: state["count"],
            deck_scores=lambda rgb: {"original_sunflower": 0.1, "imitater_sunflower": 0.1, "white_radish": 0.1},
        )
        centers = {"original": (831, 776), "imitater": (482, 714), "radish": (292, 816)}
        c.frame = lambda: object()
        c._save = lambda tag: tag
        c._verify_deck = lambda rgb: events.append("verified")
        c._ensure_seed_top = lambda: events.append("rewound-to-top") or object()

        def sweep(rgb, name, names, progress, sightings, *, fast=False):
            events.append(f"scan:{name}:{'fast' if fast else 'slow'}")
            hit = {"center": centers[name], "score": 0.95, "scroll_pos": 14 if name == "original" else 10,
                   "global_row": 8, "view_col": 2, "fast": fast}
            return rgb, hit, "found"

        def observe(rgb, names, position, sightings, *, fast=False):
            return {}

        def choose(name, rgb, center, score, step, expected_count):
            events.append(f"choose:{name}:expected{expected_count}")
            state["count"] = expected_count
            return rgb

        def tap(x, y, why=""):
            events.append(f"tap:{x},{y}")
            if why.startswith("自动选择补位"):
                state["count"] += 1
            elif "清空" in why:
                state["count"] = 0

        c._seed_sweep_forward = sweep
        c._seed_observe = observe
        c._seed_full_fast_scan = lambda rgb, name, progress, sightings: sweep(
            rgb, name, (name,), progress, sightings, fast=True,
        )
        c._click_seed_and_confirm = choose
        c._tap = tap
        rgb, info = c._ensure_seed_lineup(object())
        self.assertTrue(info["prepared"])
        self.assertEqual(state["count"], 8)
        self.assertEqual([e for e in events if e.startswith(("scan:", "choose:"))], [
            "scan:original:slow", "choose:original:expected1",
            "scan:imitater:slow", "choose:imitater:expected2",
            "scan:radish:fast", "choose:radish:expected3",
        ])
        self.assertEqual(events[0], "tap:80,1010")
        self.assertIn("rewound-to-top", events)
        self.assertEqual(events.count("verified"), 1)
        fill = [e for e in events if e.startswith("tap:") and e != "tap:80,1010"]
        self.assertEqual(len(fill), 5)
        self.assertEqual(events[-1], "verified")

    def test_valid_saved_deck_is_reused_without_clear_or_clicks(self):
        c = self.controller()
        c.vision = types.SimpleNamespace(
            deck_filled_count=lambda rgb: 8,
            deck_scores=lambda rgb: {"original_sunflower": 1.0, "imitater_sunflower": 0.871, "white_radish": 0.972},
        )
        c._tap = lambda *a, **k: (_ for _ in ()).throw(AssertionError("valid deck must not be clicked"))
        rgb = object()
        got, info = c._ensure_seed_lineup(rgb)
        self.assertIs(got, rgb)
        self.assertFalse(info["prepared"])
        self.assertTrue(info["reused_saved"])

    def test_radish_wait_ignores_transient_animation_frame_until_two_stable_matches(self):
        c = self.controller()
        taps, saved, logs = [], [], []
        c._tap = lambda x, y, why="": taps.append((x, y, why))
        c._save = lambda tag: saved.append(tag) or tag
        c.log = lambda message, level="info", data=None: logs.append(message)
        readings = [
            ({"original_sunflower": 1.0, "imitater_sunflower": 0.871, "white_radish": -0.009}, 3),
            ({"original_sunflower": 1.0, "imitater_sunflower": 0.871, "white_radish": 0.959}, 3),
            ({"original_sunflower": 1.0, "imitater_sunflower": 0.871, "white_radish": 0.960}, 3),
        ]
        # frame()只返回画面；数量与分数读取同一帧的对应读数。
        state = {"next": 0, "cur": 0}
        def frame():
            state["cur"] = state["next"]
            state["next"] += 1
            return state["cur"]
        def count(_):
            return readings[state["cur"]][1]
        def scores(_):
            return readings[state["cur"]][0]
        def advance(_):
            pass
        c.frame = frame
        c.vision = types.SimpleNamespace(deck_filled_count=count, deck_scores=scores)
        # 前两次读取成功后停止；第三次不会到达。
        with mock.patch("pvz2.coinfarm.controller.time.sleep", side_effect=advance):
            rgb = c._click_seed_and_confirm("radish", object(), (292, 819), 0.947, 1, 3)
        self.assertEqual(rgb, 2, "返回的是连续两次目标槽均达标的稳定帧")
        self.assertEqual(state["next"], 3)
        self.assertEqual(len(taps), 1)
        self.assertEqual(saved, [], "不得再把已正确选中、只是动画中的卡误报为失败")
        self.assertTrue(any("radish=0.960" in line and "稳定采样=2/2" in line for line in logs), logs)

    def test_radish_wrong_card_still_rejected_after_timeout(self):
        c = self.controller()
        clock = {"t": 0.0}
        saved = []
        c._tap = lambda *a, **k: None
        c.frame = lambda: object()
        c._save = lambda tag: saved.append(tag) or (tag + ".png")
        c.log = lambda *a, **k: None
        c.vision = types.SimpleNamespace(
            deck_filled_count=lambda rgb: 3,
            deck_scores=lambda rgb: {"original_sunflower": 1.0, "imitater_sunflower": 0.871, "white_radish": 0.12},
        )
        def sleep_tick(seconds):
            clock["t"] += seconds
        with mock.patch("pvz2.coinfarm.controller.time.monotonic", side_effect=lambda: clock["t"]), \
                mock.patch("pvz2.coinfarm.controller.time.sleep", side_effect=sleep_tick):
            with self.assertRaisesRegex(Exception, "不是白萝卜"):
                c._click_seed_and_confirm("radish", object(), (292, 819), 0.947, 1, 3)
        self.assertIn("coinfarm_seed_radish_mismatch", saved)
        self.assertGreaterEqual(clock["t"], 3.0, "真错卡要等满确认窗口后仍不达标才拒绝")

    def test_imitater_final_correct_frame_is_accepted_after_transient_break(self):
        """复现20261222 181929：最终帧已2/8且灰色复制体0.862≥0.82，连续计数被过渡帧清零误报。"""
        c = self.controller()
        saved, logs, taps = [], [], []
        c._tap = lambda x, y, why="": taps.append((x, y, why))
        c._save = lambda tag: saved.append(tag) or (tag + ".png")
        c.log = lambda message, level="info", data=None: logs.append((level, message))
        good = {"original_sunflower": 1.0, "imitater_sunflower": 0.862, "white_radish": 0.123}
        bad = {"original_sunflower": 1.0, "imitater_sunflower": 0.72, "white_radish": 0.123}
        # 交替通过/失败，最后第6次采样(t≈3.0s)真实画面已达标但连续计数只有1。
        pattern = [True, False, True, False, False, True]
        state = {"i": -1}
        c.frame = lambda: object()
        c.vision = types.SimpleNamespace(
            deck_filled_count=lambda rgb: 2,
            deck_scores=lambda rgb: good if pattern[state["i"]] else bad,
        )
        clock = {"t": 0.0}

        def sleep_tick(seconds):
            clock["t"] += 0.5  # 模拟含截图耗时的一次确认采样，6帧恰好到3.0s确认窗口末尾
            state["i"] += 1

        with mock.patch("pvz2.coinfarm.controller.time.monotonic", side_effect=lambda: clock["t"]), \
                mock.patch("pvz2.coinfarm.controller.time.sleep", side_effect=sleep_tick):
            got = c._click_seed_and_confirm("imitater", object(), (482, 716), 0.899, 10, 2)
        self.assertIsNotNone(got)
        self.assertEqual(len(taps), 1)
        self.assertFalse([tag for tag in saved if "not_stable" in tag or "mismatch" in tag])
        self.assertTrue(any("最终卡槽已达标" in msg and "不误报" in msg for _, msg in logs), logs)
        self.assertTrue(any("稳定采样=1/2，累计达标帧=3" in msg for _, msg in logs), logs)

    def test_chooser_ready_accepts_incomplete_old_deck_with_disabled_start_button(self):
        """复现20261222 154006：旧卡组5/8时右下按钮是禁用暗色，不应被当作选卡界面未就绪。"""
        c = self.controller()
        frame = object()
        c.frame = lambda: frame
        c._wait_for = lambda predicate, timeout, desc, interval=0.38: frame
        c.vision = types.SimpleNamespace(
            has_chooser=lambda rgb: True,
            match=lambda rgb, name: (1.0, (0, 0)),
            deck_filled_count=lambda rgb: 5,
            is_purple_button=lambda rgb, box, threshold: False,
        )
        clock = {"t": 0.0}
        with mock.patch("pvz2.coinfarm.controller.time.monotonic", side_effect=lambda: clock["t"]), \
                mock.patch("pvz2.coinfarm.controller.time.sleep", side_effect=lambda s: clock.__setitem__("t", clock["t"] + s)):
            got = c._wait_chooser_ready(20.0, "选择你的植物界面")
        self.assertIs(got, frame)
        self.assertLess(clock["t"], 2.0, "旧卡组未满也应在短暂入场稳定窗后进入自动重选，而不是等7秒后报错")

    def test_galaxy_green_dot_target_with_low_template_score_still_enters_kungfu(self):
        """复现1221 074738：绿点索引3、画面明确居中功夫世界，中心模板动画低分不得误报。"""
        c = self.controller()
        taps, logs = [], []
        c.frame = lambda: object()
        c._tap = lambda x, y, why="": taps.append((x, y, why))
        c.log = lambda message, level="info", data=None: logs.append((level, message))
        c.vision = types.SimpleNamespace(
            galaxy_index=lambda rgb: (3, 730.75),
            galaxy_kungfu=lambda rgb: (0.59, None),
        )
        clock = {"t": 0.0}
        with mock.patch("pvz2.coinfarm.controller.time.monotonic", side_effect=lambda: clock["t"]), \
                mock.patch("pvz2.coinfarm.controller.time.sleep", side_effect=lambda s: clock.__setitem__("t", clock["t"] + s)):
            c._navigate_galaxy_to_kungfu()
        self.assertEqual([(x, y) for x, y, _ in taps], [tuple(c.ui["galaxy_kungfu"]), tuple(c.ui["world_enter"])])
        self.assertTrue(any(level == "warning" and "索引3" in msg and "绿点" in msg for level, msg in logs), logs)
        self.assertFalse(any("中心不是已标定" in msg or "不再是功夫世界" in msg for _, msg in logs))
        self.assertGreaterEqual(clock["t"], c.cfg["galaxy_settle_timeout_seconds"], "先短暂等待动画恢复再降级到绿点主判据")

    def test_partial_coin_counter_is_rejected_and_reread_to_complete_final_value(self):
        """复现历史日志 6704/659,704 等滚动半截读数；必须忽略且短轮询到完整终值，不污染收益。"""
        c = self.controller()
        c.last_known_balance = 6_444_704
        c._run_sweeps = lambda: (19, 3.5)
        c.frame = lambda: object()
        c._save = lambda tag, **kw: tag + ".png"
        readings = [
            CounterReading(True, 6704, "6704", "fp-partial-a"),
            CounterReading(True, 64497, "64,497", "fp-partial-b"),
            CounterReading(True, 6449704, "6,449,704", "fp-final"),
            CounterReading(True, 6449704, "6,449,704", "fp-final"),
            CounterReading(False, None, "", ""),
            CounterReading(False, None, "", ""),
        ]
        it = iter(readings)
        c.vision = types.SimpleNamespace(read_counter=lambda rgb: next(it))
        with mock.patch("pvz2.coinfarm.controller.time.sleep", lambda _: None):
            got = c._collect_until_stable(trigger_at=-1000.0, round_no=51)
        self.assertEqual(got["final_value"], 6_449_704)
        self.assertEqual(got["final_counter"], "6,449,704")
        self.assertEqual(got["first_counter"], "6,449,704", "不完整过渡读数不能充当first")
        self.assertEqual(len(got["cycles"]), 2, "第一周期读到完整终值，第二周期划完后计数条消失即收稳，不再扫第三周期")
        self.assertEqual([x["stable"] for x in got["cycles"]], [0, 2])
        self.assertEqual(got["final_value"] - c.last_known_balance, 5_000)
        self.assertEqual([x["text"] for x in got["rejected_readings"]], ["6704", "64,497"])
        self.assertTrue(all(x["value"] >= c.last_known_balance for x in got["cycles"] if x["accepted"]))

    def test_coin_counter_above_yield_cap_is_not_accepted_as_final(self):
        c = self.controller()
        c.last_known_balance = 6_200_000
        c._run_sweeps = lambda: (19, 3.5)
        c.frame = lambda: object()
        c._save = lambda tag, **kw: tag + ".png"
        readings = [
            CounterReading(True, 6_999_999, "6,999,999", "fp-digit-glitch"),
            CounterReading(True, 650000, "650,000", "fp-missing-leading"),
            CounterReading(True, 6205000, "6,205,000", "fp-good"),
            CounterReading(True, 6205000, "6,205,000", "fp-good"),
            CounterReading(False, None, "", ""),
            CounterReading(False, None, "", ""),
        ]
        it = iter(readings)
        c.vision = types.SimpleNamespace(read_counter=lambda rgb: next(it))
        with mock.patch("pvz2.coinfarm.controller.time.sleep", lambda _: None):
            got = c._collect_until_stable(trigger_at=-1000.0, round_no=1)
        self.assertEqual(got["final_value"], 6_205_000)
        self.assertEqual(len(got["rejected_readings"]), 2)
        self.assertEqual(len(got["cycles"]), 2, "完整终值确认后下一完整周期读数消失即可停")

    def test_second_cycle_still_showing_same_value_requires_one_more_confirmation(self):
        """只有划完第二周期后读数消失才直接收稳；仍显示同值时沿用原两样本确认。"""
        c = self.controller()
        c.last_known_balance = 1_000_000
        c._run_sweeps = mock.Mock(return_value=(19, 3.5))
        c.frame = lambda: object()
        c._save = lambda tag, **kw: tag + ".png"
        a = CounterReading(True, 1_005_000, "1,005,000", "fp-final")
        it = iter([a, a, a, a])  # 周期1短确认两次；周期2仍同值；周期3仍同值才达2/2
        c.vision = types.SimpleNamespace(read_counter=lambda rgb: next(it))
        with mock.patch("pvz2.coinfarm.controller.time.sleep", lambda _: None):
            got = c._collect_until_stable(trigger_at=-1000.0, round_no=12)
        self.assertEqual(len(got["cycles"]), 3)
        self.assertEqual([x["stable"] for x in got["cycles"]], [0, 1, 2])
        self.assertEqual(got["final_value"], 1_005_000)
        self.assertEqual(got["strokes"], 57)

    def test_run_reads_fresh_map_baseline_before_rounds_and_checks_deck_only_once(self):
        """新任务即使从选植物界面开始，也先安全回地图重读余额；200轮/多轮过程不再逐轮查卡组。"""
        c = self.controller()
        events, logs = [], []
        c.log = lambda message, level="info", data=None: logs.append((level, message))
        c.on_progress = lambda p, s: None
        c.in_pause_menu = False
        c.frame = lambda: object()
        c.should_stop = lambda: False
        c._save = lambda tag, **kw: tag + ".png"
        c.vision = types.SimpleNamespace(
            has_chooser=lambda rgb: True,
            has_pause_menu=lambda rgb: c.in_pause_menu,
            is_ready_banner=lambda rgb, threshold=0.94: (False, 0.0),
            plant_occupancy=lambda *a, **k: {"occupied_count": 15, "occupied": list(range(15)), "pixel_counts": []},
        )

        def tap(x, y, why=""):
            events.append("tap:" + why)
            if "暂停" in why:
                c.in_pause_menu = True

        c._tap = tap
        c._read_map_balance_checked = lambda **kw: (CounterReading(True, 6_200_000, "6,200,000", "fp-map"), object())

        exits = []
        def exit_to_map():
            exits.append(c.last_known_balance)
            c.in_pause_menu = False
            return {"ok": True}

        c._exit_to_map = exit_to_map
        def ensure():
            events.append("ensure_from_map")
            c._refresh_run_baseline()
            return (960, 640)

        c.ensure_level18_on_map = ensure
        c._enter_level = lambda center: (events.append("enter_level") or object())
        c._ensure_seed_lineup = lambda rgb: (events.append("ensure_lineup") or rgb,
                                             {"prepared": False, "reused_saved": True, "filled_count": 8})
        verifies = []
        c._verify_deck = lambda rgb: events.append("verify_deck") or verifies.append(rgb)
        c._start_setup = lambda: events.append("start_setup")
        c._burst_and_trigger = lambda round_no: (events.append("burst") or {"trigger_at": time.monotonic()})
        values = iter([6_202_500, 6_205_000])
        def collect(trigger_at, round_no, fail_fast_missed_trigger=False):
            events.append(f"collect:{round_no}")
            value = next(values)
            return {"final_value": value, "final_counter": f"{value:,}", "cycles": [], "evidence": "", "rejected_readings": []}
        c._collect_until_stable = collect
        def pause():
            c.in_pause_menu = True
            events.append("pause")
        c._pause = pause
        c._restart_to_chooser = lambda: (events.append("restart_to_chooser") or object())
        with mock.patch("pvz2.coinfarm.controller.time.sleep", lambda _: None):
            got = c.run(rounds=2)
        self.assertEqual(got["completed_rounds"], 2)
        self.assertEqual(got["coin_balance_before"], 6_200_000)
        self.assertEqual(got["coin_balance_after"], 6_205_000)
        self.assertEqual(got["coins_gained"], 5_000)
        self.assertEqual(got["baseline_source"], "main_world_map_live_ocr_at_run_start")
        self.assertTrue(got["deck_checked_once_at_start"])
        self.assertEqual(len(verifies), 1, "只有启动时校验一次卡组，重开/后续轮次/漏中重试都不再读卡槽")
        self.assertEqual([r["coins_gained"] for r in got["rounds"]], [2_500, 2_500])
        self.assertEqual(got["rounds"][0]["coin_balance_before"], 6_200_000)
        self.assertEqual(exits[0], None, "从选植物界面开始时尚无本次余额；必须先回地图，不沿用历史账本")
        self.assertLess(events.index("ensure_from_map"), events.index("start_setup"))
        self.assertLess(events.index("ensure_from_map"), events.index("verify_deck"))
        self.assertEqual(events.count("verify_deck"), 1)
        self.assertTrue(any("本次起始金币余额" in msg and "6,200,000" in msg for _, msg in logs), logs)
        self.assertTrue(any("仅检查这一次" in msg for _, msg in logs), logs)
        self.assertEqual(events.count("restart_to_chooser"), 1, "只在一轮与下一轮之间重开，最后一轮完成直接退出地图")


if __name__ == "__main__":
    unittest.main()
