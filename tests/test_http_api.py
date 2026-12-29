from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import uuid

from PIL import Image

from pvz2.server import create_server


class HttpApiTest(unittest.TestCase):
    def setUp(self):
        tmp_root = os.path.join(os.path.dirname(__file__), ".tmp")
        os.makedirs(tmp_root, exist_ok=True)
        self.run_dir = os.path.join(tmp_root, "api-" + uuid.uuid4().hex)
        os.makedirs(self.run_dir, exist_ok=True)
        self.addCleanup(lambda: shutil.rmtree(self.run_dir, ignore_errors=True))
        self.httpd, self.service = create_server(
            "127.0.0.1", 0, os.path.join(self.run_dir, "api.db"), start_worker=False, logger=lambda m: None
        )
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.service.close()
        self.thread.join(timeout=2)

    def request(self, path, method="GET", body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def test_get_overview_html_js_css_icon(self):
        status, headers, raw = self.request("/api/overview")
        self.assertEqual(status, 200)
        ov = json.loads(raw)
        self.assertEqual(ov["adventure"]["summary"]["total"], 40)
        self.assertEqual(ov["adventure"]["summary"]["worlds"], 18)
        self.assertEqual(ov["adventure"]["summary"]["icons"], 40)
        self.assertEqual(ov["adventure"]["idle_squads"], 4)
        self.assertEqual({f["id"] for f in ov["features"]},
                         {"adventure", "game", "signin", "friend_like", "courtyard", "coinfarm"})
        self.assertEqual(next(f for f in ov["features"] if f["id"] == "adventure")["status"], "ready")
        cf = next(f for f in ov["features"] if f["id"] == "coinfarm")
        self.assertEqual((cf["name"], cf["status"], cf["icon"]), ("金币工坊", "ready", "coins"))
        self.assertEqual(cf["actions"][0]["id"], "run")
        self.assertEqual(ov["coinfarm"]["defaults"]["plants_per_round"], 15)
        self.assertEqual(ov["coinfarm"]["defaults"]["rounds_max"], 500)
        self.assertIsNone(ov["coinfarm"]["latest_run"])
        adv = next(f for f in ov["features"] if f["id"] == "adventure")
        self.assertIn("claim", [a["id"] for a in adv["actions"]])
        self.assertFalse(ov["adventure"]["reward_claim"]["fallback_required"])
        self.assertEqual(ov["adventure"]["reward_claim"]["due_count"], 0)
        self.assertEqual(ov["adventure"]["summary"]["available"], 40)
        self.assertIsNone(ov["signin"]["latest_run"])
        self.assertFalse(ov["signin"]["today_done"])
        signin = next(f for f in ov["features"] if f["id"] == "signin")
        self.assertEqual((signin["status"], [a["id"] for a in signin["actions"]]), ("ready", ["run"]))
        friend = next(f for f in ov["features"] if f["id"] == "friend_like")
        self.assertEqual((friend["status"], [a["id"] for a in friend["actions"]]), ("ready", ["run"]))
        self.assertIsNone(ov["friend_like"]["latest_run"])
        self.assertFalse(ov["friend_like"]["today_done"])
        courtyard = next(f for f in ov["features"] if f["id"] == "courtyard")
        self.assertEqual((courtyard["status"], [a["id"] for a in courtyard["actions"]]), ("ready", ["run"]))
        self.assertIsNone(ov["courtyard"]["latest_run"])
        self.assertEqual(ov["courtyard"]["history"], [])
        # 新版轮数档位：10 / 20 / 50 / 自定义1–500 / 连续刷。
        html = self.request("/")[2].decode("utf-8")
        for token in ('data-rounds="10"', 'data-rounds="20"', 'data-rounds="50"', 'id="cfCustomRounds"',
                      'min="1" max="500"', 'data-rounds="0"', "连续刷"):
            self.assertIn(token, html)
        self.assertIn('id="cfShutdownAfter"', html)
        self.assertIn("刷完金币后关闭游戏和MuMu模拟器", html)
        for removed in ('data-rounds="1"', 'data-rounds="3"', 'data-rounds="5"'):
            self.assertNotIn(removed, html)
        for token in ('id="btnClaim"', "一键领取已完成", "不看广告"):
            self.assertIn(token, html)
        for token in ('id="dailyView"', 'id="signinView"', 'id="btnSignin"', 'data-view="daily"'):
            self.assertIn(token, html)
        for token in ('id="friendLikeView"', 'id="btnFriendLike"', 'id="courtyardView"',
                      'id="btnCourtyard"', 'id="courtyardPlay"', 'id="courtyardCreate"',
                      '/assets/courtyard/coin_play.png', '/assets/courtyard/coin_create.png'):
            self.assertIn(token, html)
        # v3.1：只保留数据、状态与操作；旧版宣传语/数量卖点/原理说明卡全部退出可见界面。
        for token in ("本轮计划", "最近运行", "<th>总用时</th>", "开始刷金币", "一键领取已完成"):
            self.assertIn(token, html)
        for removed in ("×15", "三列同步变身株", "+4,500–5,000", "实测单轮金币 · 5,000封顶",
                        "×10", "灰色变身株", "+1,500~5,000", "一条实机验证过的闭环", 'id="cfSteps"',
                        "cf-flow glass", "cf-safety glass", "只做验证过的动作", "side-architecture", "自动化管线",
                        "看清每个探险位置的真实状态", "每个空闲小队", "按优先级和空闲小队动态派发",
                        "想看自动过程", 'class="hero-chips"', 'class="cf-lede"', 'class="signin-guards"',
                        'class="cf-precondition"', "日志完整度"):
            self.assertNotIn(removed, html)
        app_js = self.request("/web/app.js")[2].decode("utf-8")
        self.assertIn("function formatElapsed", app_js)
        self.assertIn('class="cf-duration"', app_js)
        self.assertNotIn("cfSteps", app_js)
        for token in ("shutdownAfter", "shutdown_after: shutdownAfter", "被探险计划抢占时不会关闭设备"):
            self.assertIn(token, app_js if token != "被探险计划抢占时不会关闭设备" else html)
        for token in ("renderFriendLike", "requestFriendLike", "/api/friend-like/run", "好友一键点赞并回主页",
                      "今日好友点赞已完成", "renderCourtyard", "requestCourtyard", "/api/courtyard/run",
                      "function renderCourtyard", "游玩币", "创作币"):
            self.assertIn(token, app_js)
        # 启动/接管游戏必须有持续可见的界面反馈，不能只靠瞬时toast且被旧金币任务视图遮住。
        for token in ("renderOpenGameTask", "实况 · 启动接管", "接管中…", "接管完成",
                      "btnOpenGame.classList.toggle(\"is-busy\"", "已到主界面"):
            self.assertIn(token, app_js)
        for token in ("renderPlanner", "plannerSave", "adventure_planning", "/api/adventure-plans/recommend",
                      "探险到期 · 待续跑", "plannerOptionsSignature", "plannerPickerItems", "plannerPickCardHtml",
                      "data-picker-page", "PLANNER_PAGE_SIZE = 8", "plannerTemplateDraft", "plannerTemplateStepsForApi",
                      "/api/adventure-plan-templates/save", "/api/adventure-plan-templates/apply",
                      "renderPlannerPicker", "从今日计划复制", "状态同步 "):
            self.assertIn(token, app_js)
        for token in ('id="adventurePlanner"', 'id="plannerAdd"', 'id="plannerStart"', 'id="plannerPause"', 'id="plannerRuns"',
                      'id="plannerDataNote"', 'id="plannerPicker"', 'id="plannerPickerGrid"',
                      'id="plannerPickerPages"', 'id="plannerItemButton"', 'id="plannerTemplatePane"',
                      'id="plannerTemplateSave"', 'id="plannerTemplateApplyStart"', 'id="plannerTemplateApplyDraft"',
                      'data-planner-mode="template"'):
            self.assertIn(token, html)
        css = self.request("/web/styles.css")[2].decode("utf-8")
        self.assertIn(".btn.is-busy", css)
        self.assertIn("@keyframes uiSpin", css)
        for token in (".planner-picker-overlay", ".planner-pick-card", ".planner-page-btn",
                      ".event-item > span:last-child", "overflow-wrap:anywhere", ".planner-modebar"):
            self.assertIn(token, css)
        for path, needle in (("/", "花园事务台"), ("/web/app.js", "STATUS"), ("/web/styles.css", "--jade")):
            st, hd, data = self.request(path)
            self.assertEqual(st, 200)
            self.assertIn(needle, data.decode("utf-8"))
        st, hd, data = self.request("/assets/plants/adv-001.png")
        self.assertEqual((st, hd.get_content_type()), (200, "image/png"))
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")

    def test_refresh_enqueues_task_and_can_cancel(self):
        st, _, raw = self.request("/api/adventures/refresh", "POST", {})
        self.assertEqual(st, 202)
        task = json.loads(raw)["task"]
        self.assertEqual((task["feature"], task["action"], task["status"]), ("adventure", "scan", "queued"))
        ov = json.loads(self.request("/api/overview")[2])
        self.assertEqual(ov["active_task"]["id"], task["id"])
        st, _, raw = self.request(f"/api/tasks/{task['id']}/cancel", "POST", {})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw)["status"], "cancelled")
        detail = json.loads(self.request(f"/api/tasks/{task['id']}")[2])["task"]
        self.assertEqual(detail["status"], "cancelled")
        self.assertTrue(any("已取消" in e["message"] for e in detail["events"]))
        # 终态不能再次取消
        self.assertEqual(self.request(f"/api/tasks/{task['id']}/cancel", "POST", {})[0], 409)

    def test_explore_validation_and_queue(self):
        # 已解锁位置现在可排队；使用隔离临时库注入今日耗尽/未解锁，继续覆盖安全校验。
        with self.service.store._conn() as c:
            c.execute("UPDATE adventure_states SET status='exhausted',remaining_attempts=0 WHERE item_id='adv-009'")
            c.execute("UPDATE adventure_states SET status='locked',remaining_attempts=0 WHERE item_id='adv-021'")
        for ids in (["adv-009"], ["adv-021"], ["adv-999"], [], ["adv-001", "adv-001"], ["adv-001", "adv-002", "adv-003", "adv-004", "adv-005"]):
            st, _, raw = self.request("/api/adventures/run", "POST", {"item_ids": ids})
            self.assertEqual(st, 409, (ids, raw))
            self.assertFalse(json.loads(raw)["ok"])
        st, _, raw = self.request("/api/adventures/run", "POST", {"item_ids": ["adv-001"]})
        self.assertEqual(st, 202)
        task = json.loads(raw)["task"]
        self.assertEqual(task["payload"], {"item_ids": ["adv-001"]})
        # 没有 worker 时只排队，不触碰真实设备；取消清场。
        self.request(f"/api/tasks/{task['id']}/cancel", "POST", {})

    def test_signin_enqueues_only_and_overview_exposes_state(self):
        st, _, raw = self.request("/api/signin/run", "POST", {})
        self.assertEqual(st, 202, raw)
        task = json.loads(raw)["task"]
        self.assertEqual((task["feature"], task["action"], task["payload"]), ("signin", "run", {}))
        ov = json.loads(self.request("/api/overview")[2])
        self.assertEqual(ov["active_task"]["id"], task["id"])
        self.assertIn("signin", ov)
        st, _, raw = self.request(f"/api/tasks/{task['id']}/cancel", "POST", {})
        self.assertEqual(st, 200)
        # 无worker不执行，只验证路由、队列与前端/overview字段。

    def test_courtyard_enqueues_only_and_assets_are_served(self):
        st, _, raw = self.request("/api/courtyard/run", "POST", {})
        self.assertEqual(st, 202, raw)
        task = json.loads(raw)["task"]
        self.assertEqual((task["feature"], task["action"], task["payload"]), ("courtyard", "run", {}))
        ov = json.loads(self.request("/api/overview")[2])
        self.assertEqual(ov["active_task"]["id"], task["id"])
        self.assertIn("courtyard", ov)
        self.assertEqual(ov["courtyard"]["latest_run"], None)
        for icon in ("coin_play.png", "coin_create.png"):
            st, headers, data = self.request(f"/assets/courtyard/{icon}")
            self.assertEqual((st, headers.get_content_type()), (200, "image/png"))
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        st, _, raw = self.request(f"/api/tasks/{task['id']}/cancel", "POST", {})
        self.assertEqual(st, 200)

    def test_adventure_plan_api_draft_recommend_actions(self):
        body = {"steps": [{"item_id": "adv-002", "priority": 2, "is_fallback": False},
                          {"item_id": "adv-039", "priority": 2, "is_fallback": False},
                          {"item_id": "adv-039", "priority": 1, "is_fallback": False}],
                "settings": {"auto_shutdown": False}}
        st, _, raw = self.request("/api/adventure-plans/save", "POST", body)
        self.assertEqual(st, 200, raw)
        plan = json.loads(raw)["plan"]
        self.assertEqual((plan["status"], len(plan["steps"]), plan["settings"]["auto_shutdown"]), ("planning", 3, False))
        # 推荐：P1 adv039(8h)先，然后P2同长adv039副本，再P2 adv002(2h)。
        st, _, raw = self.request("/api/adventure-plans/recommend", "POST", {"steps": [{"item_id": x["item_id"], "priority": x["priority"]} for x in plan["steps"]]})
        self.assertEqual(st, 200, raw)
        rec = json.loads(raw)["steps"]
        self.assertEqual([(x["item_id"], x["priority"]) for x in rec], [("adv-039", 1), ("adv-039", 2), ("adv-002", 2)])
        st, _, raw = self.request("/api/adventure-plans/start", "POST", {"plan_id": plan["id"]})
        self.assertEqual(st, 200, raw)
        self.assertEqual(json.loads(raw)["plan"]["status"], "active")
        ov = json.loads(self.request("/api/overview")[2])
        self.assertEqual(ov["adventure_planning"]["plan"]["status"], "active")
        self.assertEqual(ov["adventure_planning"]["scheduler"]["phase"], "queued")
        st, _, raw = self.request("/api/adventure-plans/pause", "POST", {"plan_id": plan["id"]})
        self.assertEqual(json.loads(raw)["plan"]["status"], "paused")
        self.request("/api/adventure-plans/resume", "POST", {"plan_id": plan["id"]})
        st, _, raw = self.request("/api/adventure-plans/cancel", "POST", {"plan_id": plan["id"]})
        self.assertEqual(json.loads(raw)["plan"]["status"], "cancelled")
        self.assertTrue(all(x["state"] == "cancelled" for x in json.loads(raw)["plan"]["steps"]))

    def test_adventure_template_api_crud_apply_adjust_and_running_guard(self):
        steps = [{"item_id": "adv-002", "priority": 1, "is_fallback": False},
                 {"item_id": "adv-002", "priority": 1, "is_fallback": False},
                 {"item_id": "adv-039", "priority": 2, "is_fallback": True}]
        st, _, raw = self.request("/api/adventure-plan-templates", "GET")
        self.assertEqual((st, json.loads(raw)["templates"]), (200, []))
        st, _, raw = self.request("/api/adventure-plan-templates/save", "POST",
                                  {"name": "每日小卷", "steps": steps, "settings": {"auto_shutdown": False, "allow_fallback": False}})
        self.assertEqual(st, 200, raw)
        tpl = json.loads(raw)["template"]
        self.assertEqual((tpl["name"], len(tpl["steps"]), tpl["settings"]["auto_shutdown"], tpl["settings"]["allow_fallback"]),
                         ("每日小卷", 3, False, False))
        self.assertEqual(json.loads(self.request("/api/overview")[2])["adventure_planning"]["templates"][0]["id"], tpl["id"])
        # 新增第二套，再通过同id编辑第一套（名称/步骤/设置）。
        st, _, raw = self.request("/api/adventure-plan-templates/save", "POST", {"name": "备用", "steps": steps[:1]})
        second = json.loads(raw)["template"]
        st, _, raw = self.request("/api/adventure-plan-templates/save", "POST", {
            "id": tpl["id"], "name": "每日小卷·改", "steps": steps[:2],
            "settings": {"auto_shutdown": True, "preempt_coinfarm": False}})
        edited = json.loads(raw)["template"]
        self.assertEqual(st, 200, raw)
        self.assertEqual((edited["id"], edited["name"], len(edited["steps"]), edited["settings"]["preempt_coinfarm"]),
                         (tpl["id"], "每日小卷·改", 2, False))
        self.assertEqual(len(json.loads(raw)["templates"]), 2)
        st, _, raw = self.request("/api/adventure-plan-templates/save", "POST", {"name": "坏模板", "steps": [{"item_id": "adv-999"}]})
        self.assertEqual(st, 400); self.assertFalse(json.loads(raw)["ok"])
        # 套用为今日草稿：复制步骤/开关；模板本体不被消耗或改动。
        st, _, raw = self.request("/api/adventure-plan-templates/apply", "POST", {"id": tpl["id"], "start": False})
        self.assertEqual(st, 200, raw); applied = json.loads(raw)
        self.assertEqual((applied["started"], applied["plan"]["status"], [x["item_id"] for x in applied["plan"]["steps"]]),
                         (False, "planning", ["adv-002", "adv-002"]))
        self.assertEqual((applied["plan"]["settings"]["template_id"], applied["plan"]["settings"]["template_name"]),
                         (tpl["id"], "每日小卷·改"))
        self.assertEqual(applied["adjustments"], [])
        # 今日 adv-002 的真实余量改成1：再次套用会裁剪成1步并报告，原模板仍2步。
        with self.service.store._conn() as c:
            c.execute("UPDATE adventure_states SET status='available',remaining_attempts=1 WHERE item_id='adv-002'")
        st, _, raw = self.request("/api/adventure-plan-templates/apply", "POST", {"id": tpl["id"], "start": True})
        self.assertEqual(st, 200, raw); clipped = json.loads(raw)
        self.assertTrue(clipped["started"]); self.assertEqual(clipped["plan"]["status"], "active")
        self.assertEqual(len(clipped["plan"]["steps"]), 1)
        self.assertEqual((clipped["adjustments"][0]["item_id"], clipped["adjustments"][0]["requested"], clipped["adjustments"][0]["applied"]),
                         ("adv-002", 2, 1))
        self.assertEqual(len(self.service.store.get_adventure_plan_template(tpl["id"])["steps"]), 2)
        # 活跃计划不能被套用覆盖；参数类型错误同样400。
        before = self.service.store.current_adventure_plan()["id"]
        st, _, raw = self.request("/api/adventure-plan-templates/apply", "POST", {"id": second["id"], "start": True})
        self.assertEqual(st, 400); self.assertIn("仍在执行/待处理", json.loads(raw)["error"])
        self.assertEqual(self.service.store.current_adventure_plan()["id"], before)
        st, _, raw = self.request("/api/adventure-plan-templates/apply", "POST", {"id": tpl["id"], "start": "yes"})
        self.assertEqual(st, 400)
        # 删除模板不影响已套用生成的今日计划；再删一次400。
        st, _, raw = self.request("/api/adventure-plan-templates/delete", "POST", {"id": tpl["id"]})
        self.assertEqual(st, 200); self.assertEqual(len(json.loads(raw)["templates"]), 1)
        self.assertEqual(self.service.store.current_adventure_plan()["id"], before)
        self.assertEqual(len(self.service.store.current_adventure_plan()["steps"]), 1)
        st, _, raw = self.request("/api/adventure-plan-templates/delete", "POST", {"id": tpl["id"]})
        self.assertEqual(st, 400)

    def test_friend_like_run_enqueues_one_task_only(self):
        st, _, raw = self.request("/api/friend-like/run", "POST", {})
        self.assertEqual(st, 202, raw)
        task = json.loads(raw)["task"]
        self.assertEqual((task["feature"], task["action"], task["status"]), ("friend_like", "run", "queued"))
        ov = json.loads(self.request("/api/overview")[2])
        self.assertEqual(ov["active_task"]["id"], task["id"])
        self.assertEqual(ov["friend_like"]["latest_run"], None)

    def test_coinfarm_validation_and_queue(self):
        for bad in (-1, 501, 1.5, "2", True):
            st, _, raw = self.request("/api/coinfarm/run", "POST", {"rounds": bad})
            self.assertEqual(st, 400, (bad, raw))
            self.assertFalse(json.loads(raw)["ok"])
        for good in (0, 10, 20, 50, 1, 500):
            st, _, raw = self.request("/api/coinfarm/run", "POST", {"rounds": good})
            self.assertEqual(st, 202, raw)
            task = json.loads(raw)["task"]
            self.assertEqual((task["feature"], task["action"], task["payload"]), ("coinfarm", "run", {"rounds": good}))
            self.request(f"/api/tasks/{task['id']}/cancel", "POST", {})
        # 新增可选关机：显式true才写入，默认旧客户端 payload 不变。
        st, _, raw = self.request("/api/coinfarm/run", "POST", {"rounds": 80, "shutdown_after": True})
        self.assertEqual(st, 202, raw)
        task = json.loads(raw)["task"]
        self.assertEqual(task["payload"], {"rounds": 80, "shutdown_after": True})
        self.request(f"/api/tasks/{task['id']}/cancel", "POST", {})
        for bad in (1, 0, "true", None, []):
            st, _, raw = self.request("/api/coinfarm/run", "POST", {"rounds": 10, "shutdown_after": bad})
            self.assertEqual(st, 400, (bad, raw))
        # 没有启动 worker 的测试绝不会触碰真实设备。

    def test_claim_rewards_enqueues_only(self):
        st, _, raw = self.request("/api/adventures/claim", "POST", {})
        self.assertEqual(st, 202, raw)
        task = json.loads(raw)["task"]
        self.assertEqual((task["feature"], task["action"], task["payload"]), ("adventure", "claim", {}))
        st, _, raw = self.request(f"/api/tasks/{task['id']}/cancel", "POST", {})
        self.assertEqual(st, 200)
        # 临时库无真实设备可触碰，且 start_worker=False，仅验证入队协议。

    def test_task_history_api_returns_all_events_and_live_tail(self):
        task = self.service.store.create_task("coinfarm", "run", {"rounds": 300})
        for i in range(1, 421):
            self.service.store.add_event(task["id"], f"第{i}轮记录：" + "长文本" * 24)
        expected = 421  # add_event 420 条 + create_task 自动写入的 1 条创建事件。

        st, _, raw = self.request(f"/api/tasks/{task['id']}")
        self.assertEqual(st, 200, raw)
        detail = json.loads(raw)["task"]
        # 旧接口默认只返回最早 300 条；完整历史必须突破这个上限，尾部第 420 轮不能丢。
        self.assertEqual(len(detail["events"]), expected)
        self.assertEqual(detail["event_count"], expected)
        self.assertEqual(detail["event_page"], {
            "total": expected, "matched": expected, "returned": expected,
            "has_more": False, "before_id": None, "after_id": None,
        })
        self.assertIn("第420轮记录", detail["events"][-1]["message"])

        st, _, raw = self.request(f"/api/tasks/{task['id']}?limit=50")
        page = json.loads(raw)["task"]
        self.assertEqual(len(page["events"]), 50)
        self.assertEqual(page["event_page"]["total"], expected)
        self.assertTrue(page["event_page"]["has_more"])
        self.assertEqual(page["events"][0]["id"], detail["events"][0]["id"])

        after_id = detail["events"][-11]["id"]
        st, _, raw = self.request(f"/api/tasks/{task['id']}?after_id={after_id}&limit=5")
        self.assertEqual(st, 200, raw)
        inc = json.loads(raw)["task"]
        self.assertEqual([e["id"] for e in inc["events"]], [e["id"] for e in detail["events"][-10:-5]])
        self.assertEqual(inc["event_page"]["matched"], 10)
        self.assertTrue(inc["event_page"]["has_more"])

        before_id = detail["events"][-10]["id"]
        st, _, raw = self.request(f"/api/tasks/{task['id']}?before_id={before_id}&limit=5")
        earlier = json.loads(raw)["task"]
        self.assertEqual([e["id"] for e in earlier["events"]], [e["id"] for e in detail["events"][-15:-10]])
        self.assertTrue(earlier["event_page"]["has_more"])

        st, _, raw = self.request("/api/tasks?limit=10&offset=0")
        listing = json.loads(raw)
        self.assertEqual((st, listing["total"], len(listing["tasks"])), (200, 1, 1))
        summary = listing["tasks"][0]
        self.assertEqual((summary["id"], summary["event_count"], summary["feature"]), (task["id"], expected, "coinfarm"))
        self.assertNotIn("result", summary)
        self.assertNotIn("payload", summary)
        st, _, raw = self.request("/api/tasks?feature=adventure")
        self.assertEqual((st, json.loads(raw)["total"]), (200, 0))
        self.assertEqual(self.request("/api/tasks?limit=0")[0], 400)
        self.assertEqual(self.request(f"/api/tasks/{task['id']}?limit=0")[0], 400)
        self.assertEqual(self.request(f"/api/tasks/{task['id']}?before_id=1&after_id=2")[0], 400)

        # 概览 / 运行中任务必须携带最近 300 条（而不是最早的 300 条），
        # 否则第 20 多轮之后的日志永远不会出现在金币工坊实时流水与手工刷新中。
        self.service.store.claim_next_task()
        ov = json.loads(self.request("/api/overview")[2])
        active = ov["active_task"]
        self.assertEqual(active["event_count"], expected)
        self.assertEqual(len(active["events"]), 300)
        self.assertTrue(active["events_limited"])
        self.assertEqual(active["events_showing"], 300)
        self.assertIn("第420轮记录", active["events"][-1]["message"])
        self.assertNotIn("任务已创建", active["events"][0]["message"])

    def test_ui_v3_activity_center_and_theme_assets(self):
        html = self.request("/")[2].decode("utf-8")
        for token in (
            'id="activityView"', 'id="activityTaskList"', 'id="activityLog"',
            'id="activityFeatureFilters"', 'id="activityCancelTask"', 'id="activityFollowLatest"',
            'id="navActivity"', 'data-view="activity"', 'id="cfOpenActivity"',
            'id="advOpenActivity"', 'id="advTabBoard"', 'id="advTabPlanner"',
            'href="/web/theme.css"', 'id="adventureView"',
        ):
            self.assertIn(token, html)
        # 执行流水是独立的 view，不再伪装成“跳去植物探险再滚动定位”。
        self.assertNotIn('href="#activity"', html)
        self.assertNotIn('data-view-link="adventure"', html)
        self.assertNotIn('data-adventure-only hidden>', html)
        self.assertEqual(html.count('id="adventureView"'), 1)
        app_js = self.request("/web/app.js")[2].decode("utf-8")
        for token in (
            "async function loadActivityTasks", "async function openActivityTask", "async function pollActivityDetail",
            "after_id=${lastId}", "已全部显示", "const target = [\"adventure\", \"daily\", \"activity\"]",
            "function applyAdventureTab", "function paintCoinfarmLog", "openCurrentActivity",
        ):
            self.assertIn(token, app_js)
        st, _, raw = self.request("/web/theme.css")
        self.assertEqual(st, 200)
        theme = raw.decode("utf-8")
        for token in (
            ".activity-shell", ".task-list-item", ".activity-log-row", ".task-stat-grid",
            ".cf-monitor", ".adventure-view", ".planner-picker-dialog", "grid-template-columns: 322px minmax(0, 1fr)",
            "@media (max-width: 1040px)",
        ):
            self.assertIn(token, theme)

    def test_ui_v3_1_horizontal_plant_paging_and_no_marketing_copy(self):
        html = self.request("/")[2].decode("utf-8")
        for token in ('id="plantsPager"', 'id="plantsPrev"', 'id="plantsNext"', 'id="plantsPageNumbers"'):
            self.assertIn(token, html)
        # 植物列表不再按世界纵向堆叠；由独立分页条左右翻页。
        for removed in ("hero-chips", "heroTabs", "heroWorlds", "heroTotal", "signin-guards",
                        "cf-precondition", "cf-coin-stage", "claim-hint", "每天只", "实机领取验证暂定明天"):
            self.assertNotIn(removed, html)
        app_js = self.request("/web/app.js")[2].decode("utf-8")
        for token in (
            "function measurePlantPageSize", "function goPlantsPage", "function schedulePlantFit",
            "plantPageDirection", 'data-plant-page="${p}"', "plants-page-gap", "pointerType === \"mouse\"",
            "slide-${plantPageDirection}", "ResizeObserver(() => schedulePlantFit())",
            "goPlantsPage(plantPage + (dx < 0 ? 1 : -1))", "paintCoinfarmLog",
        ):
            self.assertIn(token, app_js)
        for removed in ("点击卡片或按钮选择", "还没有运行记录，选择轮数后开始第一轮金币之旅",
                        "今天只做了只读主页观察", "每日幂等保护已生效", "总用时 ÷ 已完成轮数",
                        "完整保留 · 无截断", "正在编辑新每日模板 · 配置后保存"):
            self.assertNotIn(removed, app_js)
        theme = self.request("/web/theme.css")[2].decode("utf-8")
        for token in (
            ".plants-pager", ".plants-arrow", ".plants-page-btn", "@keyframes plantsSlideNext",
            "grid-template-columns: repeat(auto-fill, minmax(205px, 1fr))", "overflow: hidden; scrollbar-gutter: auto",
        ):
            self.assertIn(token, theme)

    def test_login_method_api_per_request_selection_and_runtime_default(self):
        st, _, raw = self.request("/api/login-methods")
        self.assertEqual(st, 200, raw)
        info = json.loads(raw)
        self.assertEqual((info["login_mode"], info["default_login_mode"]), ("wechat", "wechat"))
        self.assertIsNone(info["error"])
        methods = {m["id"]: m for m in info["methods"]}
        self.assertEqual(list(methods), ["wechat", "qq", "official", "taptap"])
        self.assertTrue(methods["wechat"]["available"] and methods["wechat"]["verified"])
        self.assertTrue(methods["wechat"]["recommended"])
        self.assertTrue(methods["qq"]["available"] and methods["qq"]["verified"])
        self.assertEqual(methods["qq"]["package"], "com.tencent.tmgp.pvz2hdtxyyb")
        self.assertEqual(methods["official"]["package"], "com.popcap.pvz2cthdbk")
        self.assertTrue(methods["official"]["available"] and methods["official"]["verified"])
        self.assertFalse(methods["official"]["recommended"])
        self.assertTrue(methods["taptap"]["available"])
        self.assertFalse(methods["taptap"]["verified"])
        self.assertEqual(methods["taptap"]["status"], "unverified")
        ov = json.loads(self.request("/api/overview")[2])
        self.assertEqual(ov["environment"]["login_mode"], "wechat")
        self.assertEqual([m["id"] for m in ov["environment"]["login_methods"]],
                         ["wechat", "qq", "official", "taptap"])
        self.assertIsNone(ov["environment"]["login_error"])

        # 无效或类型错误的登录方式必须在排队前被拒绝，不能静默退化成官方登录。
        for bad in ("weixin", "qzone", 1, True, [], {}):
            st, _, raw = self.request("/api/system/open-game", "POST", {"login_mode": bad})
            self.assertEqual(st, 400, (bad, raw))
            self.assertFalse(json.loads(raw)["ok"])
        self.assertIsNone(self.service.store.active_task())

        # 每次启动可以显式指定方式：显式 TapTap 只写入本次任务 payload，默认仍为微信。
        st, _, raw = self.request("/api/system/open-game", "POST", {"login_mode": " TapTap "})
        self.assertEqual(st, 202, raw)
        task = json.loads(raw)["task"]
        self.assertEqual((task["feature"], task["action"], task["payload"]),
                         ("game", "open_game", {"login_mode": "taptap"}))
        self.request(f"/api/tasks/{task['id']}/cancel", "POST", {})
        st, _, raw = self.request("/api/system/open-game", "POST", {})
        self.assertEqual(st, 202, raw)
        task = json.loads(raw)["task"]
        self.assertEqual(task["payload"], {})
        self.request(f"/api/tasks/{task['id']}/cancel", "POST", {})
        self.assertEqual(self.service.config["game"]["login_mode"], "wechat")
        self.assertEqual(self.service.config["game"]["package"], "com.tencent.tmgp.pvz2hdtxyyb")

        # 运行期默认选择：只改内存中的服务配置，不写回 config.json。
        st, _, raw = self.request("/api/system/login-mode", "POST", {"login_mode": "TapTap"})
        self.assertEqual(st, 200, raw)
        info = json.loads(raw)
        self.assertEqual(info["login_mode"], "taptap")
        self.assertEqual(self.service.config["game"]["login_mode"], "taptap")
        self.assertEqual(self.service.config["game"]["package"], "com.popcap.pvz2cthdbk")
        ov = json.loads(self.request("/api/overview")[2])
        self.assertEqual(ov["environment"]["login_mode"], "taptap")
        with open(os.path.join(os.path.dirname(__file__), "..", "config.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["game"]["login_mode"], "wechat")
        for bad in ("weixin", "", "   ", None, 3):
            st, _, raw = self.request("/api/system/login-mode", "POST", {"login_mode": bad})
            self.assertEqual(st, 400, (bad, raw))
        self.assertEqual(self.service.config["game"]["login_mode"], "taptap")
        # 切到应用宝微信模式时同步切回对应渠道包。
        self.assertEqual(self.request("/api/system/login-mode", "POST", {"login_mode": "wechat"})[0], 200)
        self.assertEqual(self.service.config["game"]["package"], "com.tencent.tmgp.pvz2hdtxyyb")

    def test_login_picker_frontend_is_wired_before_open_game(self):
        html = self.request("/")[2].decode("utf-8")
        for token in ('id="loginPicker"', 'id="loginPickerMethods"', 'id="loginPickerConfirm"',
                      'id="loginPickerConfirmText"', "先选择本次登录方式", "不会自动尝试其他登录方式",
                      "选择会作为本次服务运行期间的默认登录方式"):
            self.assertIn(token, html)
        app_js = self.request("/web/app.js")[2].decode("utf-8")
        for token in ("function loginMethodList", "function renderLoginPicker", "function openLoginPicker",
                      "function confirmLoginPicker", "/api/system/login-mode",
                      "await api(\"/api/system/open-game\", { method: \"POST\", body: JSON.stringify({ login_mode: method.id }) })",
                      "data-login-method", "loginPromptDismissed", "未完成全链路验证", "不会代填或绕过"):
            self.assertIn(token, app_js)
        # 顶栏按钮现在只能打开选择器，不得再直接提交启动任务绕过登录方式。
        direct = 'dom.btnOpenGame.addEventListener("click", () => {\n    if (overview && overview.active_task) return;\n    submitTask("/api/system/open-game"'
        self.assertNotIn(direct, app_js)
        theme = self.request("/web/theme.css")[2].decode("utf-8")
        for token in (".login-picker-overlay", ".login-picker-dialog", ".login-method.is-selected",
                      ".login-badge.is-unverified", ".login-picker-footnote",
                      "@media (max-width: 560px)"):
            self.assertIn(token, theme)

    def test_unknown_route_and_traversal(self):
        self.assertEqual(self.request("/api/nope")[0], 404)
        self.assertEqual(self.request("/assets/../config.json")[0], 403)


if __name__ == "__main__":
    unittest.main()
