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
        self.assertEqual({f["id"] for f in ov["features"]}, {"adventure", "game", "signin", "friend_like", "coinfarm"})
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
        for token in ('id="signinView"', 'id="btnSignin"', 'data-view="signin"'):
            self.assertIn(token, html)
        for token in ('id="friendLikeView"', 'id="btnFriendLike"', 'data-view="friend_like"', "金色像素", "确认已经回到主界面"):
            self.assertIn(token, html)
        # 2026-12-17 简洁版金币页：旧资料移除、顶部数据纠正、历史新增真实总用时列。
        for token in ("×15", "三列同步变身株", "+4,500–5,000", "实测单轮金币 · 5,000封顶", "<th>总用时</th>"):
            self.assertIn(token, html)
        for removed in ("×10", "灰色变身株", "+1,500~5,000", "一条实机验证过的闭环", 'id="cfSteps"',
                        "cf-flow glass", "cf-safety glass", "只做验证过的动作", "side-architecture", "自动化管线"):
            self.assertNotIn(removed, html)
        app_js = self.request("/web/app.js")[2].decode("utf-8")
        self.assertIn("function formatElapsed", app_js)
        self.assertIn('class="cf-duration"', app_js)
        self.assertNotIn("cfSteps", app_js)
        for token in ("shutdownAfter", "shutdown_after: shutdownAfter", "被探险计划抢占时不会关闭设备"):
            self.assertIn(token, app_js if token != "被探险计划抢占时不会关闭设备" else html)
        for token in ("renderFriendLike", "requestFriendLike", "/api/friend-like/run", "按钮由金色变灰", "好友一键点赞并回主页"):
            self.assertIn(token, app_js)
        # 启动/接管游戏必须有持续可见的界面反馈，不能只靠瞬时toast且被旧金币任务视图遮住。
        for token in ("renderOpenGameTask", "实况 · 启动接管", "接管中…", "接管完成",
                      "btnOpenGame.classList.toggle(\"is-busy\"", "可以开始后续任务"):
            self.assertIn(token, app_js)
        for token in ("renderPlanner", "plannerSave", "adventure_planning", "/api/adventure-plans/recommend",
                      "探险到期 · 待续跑", "plannerOptionsSignature", "plannerPickerItems", "plannerPickCardHtml",
                      "data-picker-page", "PLANNER_PAGE_SIZE = 8", "plannerTemplateDraft", "plannerTemplateStepsForApi",
                      "/api/adventure-plan-templates/save", "/api/adventure-plan-templates/apply",
                      "renderPlannerPicker", "从今日计划复制", "规划列表已同步探险状态"):
            self.assertIn(token, app_js)
        for token in ('id="adventurePlanner"', 'id="plannerAdd"', 'id="plannerStart"', 'id="plannerPause"', 'id="plannerRuns"',
                      'id="plannerDataNote"', "同一植物同时只能1条", 'id="plannerPicker"', 'id="plannerPickerGrid"',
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

    def test_unknown_route_and_traversal(self):
        self.assertEqual(self.request("/api/nope")[0], 404)
        self.assertEqual(self.request("/assets/../config.json")[0], 403)


if __name__ == "__main__":
    unittest.main()
