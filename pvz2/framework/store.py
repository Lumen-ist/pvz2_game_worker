"""SQLite 持久化：植物名录之上的动态状态、任务、任务事件。

数据库文件：data/pvz2.db。首次启动用 data/adventure_catalog.json 的实机基线播种；
之后每次扫描/执行只更新动态状态，不改静态名录。
"""

from __future__ import annotations

import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime
from typing import Any

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_DB = os.path.join(ROOT, "data", "pvz2.db")
CATALOG = os.path.join(ROOT, "data", "adventure_catalog.json")


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _json(value: Any) -> str:
    return json.dumps(value if value is not None else {}, ensure_ascii=False)


class Store:
    def __init__(self, db_path: str = DEFAULT_DB, catalog_path: str = CATALOG):
        self.db_path = db_path
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        with open(catalog_path, encoding="utf-8") as f:
            self.catalog = json.load(f)
        self._init()

    @contextmanager
    def _conn(self):
        """每次操作独立连接；退出时提交并真正关闭，避免 Windows 文件句柄/WAL 泄漏。"""
        c = sqlite3.connect(self.db_path, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()

    def _init(self):
        with self._conn() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS adventure_states (
                    item_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    remaining_attempts INTEGER,
                    observed_at TEXT NOT NULL,
                    source TEXT NOT NULL,
                    details TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE IF NOT EXISTS app_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    feature TEXT NOT NULL,
                    action TEXT NOT NULL,
                    payload TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL,
                    progress REAL NOT NULL DEFAULT 0,
                    current_step TEXT NOT NULL DEFAULT '',
                    cancel_requested INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    started_at TEXT,
                    finished_at TEXT,
                    result TEXT,
                    error TEXT
                );
                CREATE TABLE IF NOT EXISTS task_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    ts TEXT NOT NULL,
                    level TEXT NOT NULL DEFAULT 'info',
                    message TEXT NOT NULL,
                    data TEXT NOT NULL DEFAULT '{}'
                );
                CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, created_at);
                CREATE INDEX IF NOT EXISTS idx_events_task ON task_events(task_id, id);
                CREATE TABLE IF NOT EXISTS coinfarm_runs (
                    task_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    rounds_requested INTEGER NOT NULL,
                    rounds_completed INTEGER NOT NULL DEFAULT 0,
                    coin_balance_before INTEGER,
                    coin_balance_after INTEGER,
                    coins_gained INTEGER,
                    data TEXT NOT NULL DEFAULT '{}',
                    error TEXT
                );
                CREATE TABLE IF NOT EXISTS adventure_claims (
                    task_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    mode TEXT NOT NULL DEFAULT 'predict',
                    claimed_count INTEGER NOT NULL DEFAULT 0,
                    reconciled_count INTEGER NOT NULL DEFAULT 0,
                    data TEXT NOT NULL DEFAULT '{}',
                    error TEXT
                );
                CREATE TABLE IF NOT EXISTS signin_runs (
                    task_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    local_date TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    claimed INTEGER NOT NULL DEFAULT 0,
                    verification TEXT NOT NULL DEFAULT 'pending',
                    data TEXT NOT NULL DEFAULT '{}',
                    error TEXT
                );
                """
            )
            c.execute("INSERT OR IGNORE INTO app_state(key,value) VALUES('idle_squads','4')")
            c.execute("INSERT OR IGNORE INTO app_state(key,value) VALUES('total_squads','4')")
            c.execute(
                "INSERT OR IGNORE INTO app_state(key,value) VALUES('last_sync',?)",
                (json.dumps({"at": self.catalog["captured_at"], "source": "baseline_capture"}, ensure_ascii=False),),
            )
            for item in self.catalog["items"]:
                # initial 是历史首帧；若名录带最新实机观测，则新库以最新盘点为起点。
                init = item.get("current_observation") or item["initial"]
                observed_at = init.get("at", self.catalog["captured_at"])
                source = "roster_snapshot" if item.get("current_observation") else "baseline_capture"
                c.execute(
                    """INSERT OR IGNORE INTO adventure_states
                       (item_id,status,remaining_attempts,observed_at,source,details)
                       VALUES(?,?,?,?,?,?)""",
                    (
                        item["id"], init["status"], init.get("remaining_attempts", init.get("attempts")), observed_at,
                        source, _json({"note": "首帧来自最新实机盘点" if item.get("current_observation") else "首帧来自 2026-12-16 实机逐页盘点"}),
                    ),
                )

    # -------------------------------------------------------------- app_state

    def get_meta(self, key: str, default=None):
        with self._conn() as c:
            row = c.execute("SELECT value FROM app_state WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_meta(self, key: str, value: str):
        with self._conn() as c:
            c.execute(
                "INSERT INTO app_state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    # -------------------------------------------------------------- adventure

    def adventure_state_map(self) -> dict[str, dict]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM adventure_states").fetchall()
        out = {}
        for r in rows:
            try:
                details = json.loads(r["details"])
            except Exception:
                details = {}
            out[r["item_id"]] = {
                "status": r["status"],
                "remaining_attempts": r["remaining_attempts"],
                "observed_at": r["observed_at"],
                "source": r["source"],
                "details": details,
            }
        return out

    def apply_adventure_scan(self, observations: list[dict], *, idle_squads=None,
                             total_squads=None, source="vision_scan", observed_at=None) -> dict:
        """observations: [{item_id,status,confidence,evidence}]。保留已知次数，不瞎改。"""
        ts = observed_at or now_iso()
        changed = []
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            old_rows = {r["item_id"]: dict(r) for r in c.execute("SELECT * FROM adventure_states").fetchall()}
            for obs in observations:
                item_id = obs["item_id"]
                old = old_rows.get(item_id)
                if old is None:
                    continue
                status = obs["status"]
                attempts = old["remaining_attempts"]
                if status == "exhausted":
                    attempts = 0
                elif status == "locked":
                    attempts = None
                elif status == "available":
                    if old["status"] == "exhausted" and attempts == 0:
                        # 新的一天可能重置次数，但 OCR 未接入前不能编数字：显示待同步。
                        attempts = None
                elif status == "exploring":
                    # 实机复核：点击开始后列表的“剩余次数”不变（例：开始前3、探险中仍显示3）。
                    # 因此只依据画面/已知值，不在开始动作上擅自减1。
                    attempts = old["remaining_attempts"]
                elif status == "unknown":
                    # 全新区块不更新状态，保留上次已知，只在 details 提示待确认。
                    attempts = old["remaining_attempts"]
                    status = old["status"] if old["status"] != "unknown" else "unknown"
                    obs = dict(obs, uncertain=True)
                # 画面可读时允许一并写入真实剩余次数（例如新解锁位置、游戏恢复次数后的盘点）。
                # 没带该字段的普通状态扫描仍保留旧值，绝不凭OCR猜测扣次数。
                if status != "unknown" and status not in ("locked",) and obs.get("remaining_attempts") is not None:
                    attempts = max(0, int(obs["remaining_attempts"]))
                try:
                    old_details = json.loads(old["details"] or "{}")
                except Exception:
                    old_details = {}
                details = {
                    "slot": obs.get("slot"),
                    "confidence": obs.get("confidence", 0),
                    "evidence": obs.get("evidence", {}),
                    "observed_status": obs["status"],
                }
                # 全量扫描只更新当前状态证据，不能丢掉系统启动预测的精确起点；
                # 否则计时预测会在下一次扫描后退化，这也是旧 adv-002 丢失 started_estimate 的原因。
                if old_details.get("started_estimate"):
                    details["started_estimate"] = old_details["started_estimate"]
                if old_details.get("last_claimed_estimate"):
                    details["last_claimed_estimate"] = old_details["last_claimed_estimate"]
                c.execute(
                    """UPDATE adventure_states SET status=?,remaining_attempts=?,observed_at=?,source=?,details=?
                       WHERE item_id=?""",
                    (status, attempts, ts, source, _json(details), item_id),
                )
                if status != old["status"] or attempts != old["remaining_attempts"]:
                    changed.append({"item_id": item_id, "from": old["status"], "to": status,
                                    "attempts": [old["remaining_attempts"], attempts]})
            # 空闲小队 = 总小队 - 探险中 - 已完成待领取（已完成仍占小队，领取后才释放）。
            if idle_squads is None:
                total_row = c.execute("SELECT value FROM app_state WHERE key='total_squads'").fetchone()
                total_n = int(total_row["value"]) if total_row else 4
                rows_now = c.execute("SELECT status,COUNT(*) AS n FROM adventure_states GROUP BY status").fetchall()
                counts_now = {r["status"]: r["n"] for r in rows_now}
                idle_squads = max(0, total_n - counts_now.get("exploring", 0) - counts_now.get("completed", 0))
            if idle_squads is not None:
                c.execute("UPDATE app_state SET value=? WHERE key='idle_squads'", (str(int(idle_squads)),))
            if total_squads is not None:
                c.execute("UPDATE app_state SET value=? WHERE key='total_squads'", (str(int(total_squads)),))
            c.execute(
                "INSERT INTO app_state(key,value) VALUES('last_sync',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (_json({"at": ts, "source": source}),),
            )
        return {"at": ts, "changed": changed, "count": len(observations)}

    def mark_exploration_started(self, item_id: str) -> dict:
        """点击最终开始后立即记一笔本地预测，下一次全量扫描以屏幕为准覆盖状态。"""
        ts = now_iso()
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            old = c.execute("SELECT * FROM adventure_states WHERE item_id=?", (item_id,)).fetchone()
            if old is None:
                raise KeyError(item_id)
            # 实机：出发后“剩余次数”不立即减少；保留开始前画面显示值。
            attempts = old["remaining_attempts"]
            idle = int(c.execute("SELECT value FROM app_state WHERE key='idle_squads'").fetchone()["value"])
            idle = max(0, idle - 1)
            details = json.loads(old["details"] or "{}")
            details["started_estimate"] = {"at": ts, "remaining_attempts": attempts, "idle_squads": idle}
            c.execute(
                """UPDATE adventure_states SET status='exploring',remaining_attempts=?,observed_at=?,source=?,details=?
                   WHERE item_id=?""",
                (attempts, ts, "executor_after_start", _json(details), item_id),
            )
            c.execute("UPDATE app_state SET value=? WHERE key='idle_squads'", (str(idle),))
            c.execute(
                "INSERT INTO app_state(key,value) VALUES('last_sync',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (_json({"at": ts, "source": "executor_after_start"}),),
            )
        return {"item_id": item_id, "status": "exploring", "remaining_attempts": attempts, "idle_squads": idle}

    def mark_adventure_claimed(self, item_id: str, *, source="claim_verified", evidence=None) -> dict:
        """实机确认完成探险已领奖后写回：可用、次数-1、释放一支小队。

        也用于预测命中但屏幕实际已是“可开始”的对账（可能已被用户在外部领取）。
        对已 available 的项目幂等，不重复扣次数或增加空闲小队。
        """
        ts = now_iso()
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            old = c.execute("SELECT * FROM adventure_states WHERE item_id=?", (item_id,)).fetchone()
            if old is None:
                raise KeyError(item_id)
            try:
                details = json.loads(old["details"] or "{}")
            except Exception:
                details = {}
            if old["status"] == "available":
                return {"item_id": item_id, "changed": False, "already_available": True,
                        "remaining_attempts": old["remaining_attempts"]}
            attempts = old["remaining_attempts"]
            if old["status"] in ("exploring", "completed") and attempts is not None and attempts > 0:
                # 实机：出发时列表仍显示旧次数；在“完成探险”领取后实际减少一次。
                attempts -= 1
            total_row = c.execute("SELECT value FROM app_state WHERE key='total_squads'").fetchone()
            total_n = int(total_row["value"]) if total_row else 4
            idle_row = c.execute("SELECT value FROM app_state WHERE key='idle_squads'").fetchone()
            idle = min(total_n, int(idle_row["value"]) + 1) if idle_row else 0
            details["last_claimed_estimate"] = {
                "at": ts, "after_status": "available", "remaining_attempts": attempts,
                "evidence": evidence or {}, "source": source,
            }
            c.execute(
                """UPDATE adventure_states SET status='available',remaining_attempts=?,observed_at=?,source=?,details=?
                   WHERE item_id=?""",
                (attempts, ts, source, _json(details), item_id),
            )
            c.execute("UPDATE app_state SET value=? WHERE key='idle_squads'", (str(idle),))
            c.execute(
                "INSERT INTO app_state(key,value) VALUES('last_sync',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (_json({"at": ts, "source": source}),),
            )
        return {"item_id": item_id, "changed": True, "already_available": False,
                "status": "available", "remaining_attempts": attempts, "idle_squads": idle}

    # -------------------------------------------------------- adventure claims

    def start_adventure_claim_run(self, task_id: str, mode: str = "predict"):
        with self._conn() as c:
            c.execute(
                """INSERT OR REPLACE INTO adventure_claims
                   (task_id,status,started_at,mode,claimed_count,reconciled_count,data)
                   VALUES(?, 'running', ?, ?, 0, 0, '{}')""",
                (task_id, now_iso(), mode),
            )

    def update_adventure_claim_run(self, task_id: str, **fields):
        allowed = {"status", "finished_at", "mode", "claimed_count", "reconciled_count", "data", "error"}
        parts, values = [], []
        for k, v in fields.items():
            if k not in allowed:
                continue
            parts.append(f"{k}=?")
            values.append(_json(v) if k == "data" and not isinstance(v, str) else v)
        if not parts:
            return
        values.append(task_id)
        with self._conn() as c:
            c.execute(f"UPDATE adventure_claims SET {','.join(parts)} WHERE task_id=?", values)

    def _claim_row(self, row):
        d = dict(row)
        try:
            d["data"] = json.loads(d.get("data") or "{}")
        except Exception:
            d["data"] = {}
        return d

    def latest_adventure_claim(self):
        with self._conn() as c:
            row = c.execute("SELECT * FROM adventure_claims ORDER BY started_at DESC, rowid DESC LIMIT 1").fetchone()
        return self._claim_row(row) if row else None

    def list_adventure_claims(self, limit: int = 6):
        with self._conn() as c:
            rows = c.execute("SELECT * FROM adventure_claims ORDER BY started_at DESC, rowid DESC LIMIT ?", (int(limit),)).fetchall()
        return [self._claim_row(r) for r in rows]

    # ------------------------------------------------------------- daily sign-in

    def start_signin_run(self, task_id: str, local_date: str):
        with self._conn() as c:
            c.execute(
                """INSERT OR REPLACE INTO signin_runs
                   (task_id,status,local_date,started_at,claimed,verification,data)
                   VALUES(?, 'running', ?, ?, 0, 'pending', '{}')""",
                (task_id, local_date, now_iso()),
            )

    def update_signin_run(self, task_id: str, **fields):
        allowed = {"status", "finished_at", "claimed", "verification", "data", "error"}
        parts, values = [], []
        for k, v in fields.items():
            if k in allowed:
                parts.append(f"{k}=?")
                values.append(_json(v) if k == "data" and not isinstance(v, str) else v)
        if not parts:
            return
        values.append(task_id)
        with self._conn() as c:
            c.execute(f"UPDATE signin_runs SET {','.join(parts)} WHERE task_id=?", values)

    def _signin_row(self, row):
        d = dict(row)
        try:
            d["data"] = json.loads(d.get("data") or "{}")
        except Exception:
            d["data"] = {}
        d["claimed"] = bool(d.get("claimed"))
        return d

    def latest_signin_run(self):
        with self._conn() as c:
            row = c.execute("SELECT * FROM signin_runs ORDER BY started_at DESC, rowid DESC LIMIT 1").fetchone()
        return self._signin_row(row) if row else None

    def list_signin_runs(self, limit: int = 8):
        with self._conn() as c:
            rows = c.execute("SELECT * FROM signin_runs ORDER BY started_at DESC, rowid DESC LIMIT ?", (int(limit),)).fetchall()
        return [self._signin_row(r) for r in rows]

    def signin_done_today(self, local_date: str) -> bool:
        """只有真正发出过领取动作或已确认过绿勾才阻止同日重复；纯失败/只读尝试允许重试。"""
        with self._conn() as c:
            row = c.execute(
                "SELECT 1 FROM signin_runs WHERE local_date=? AND status IN ('verified','already_verified','uncertain') LIMIT 1",
                (local_date,),
            ).fetchone()
        return row is not None

    # -------------------------------------------------------------- tasks

    def create_task(self, feature: str, action: str, payload: dict | None = None) -> dict:
        task = {
            "id": uuid.uuid4().hex[:12],
            "feature": feature,
            "action": action,
            "payload": payload or {},
            "status": "queued",
            "progress": 0,
            "current_step": "排队等待设备",
            "created_at": now_iso(),
        }
        with self._conn() as c:
            c.execute(
                """INSERT INTO tasks(id,feature,action,payload,status,progress,current_step,created_at)
                   VALUES(:id,:feature,:action,:payload,'queued',0,:current_step,:created_at)""",
                {**task, "payload": _json(task["payload"])},
            )
            c.execute(
                "INSERT INTO task_events(task_id,ts,message) VALUES(?,?,?)",
                (task["id"], now_iso(), "任务已创建，等待串行执行器领取"),
            )
        return task

    def recover_orphans(self):
        """上次服务退出时未结束的任务标记为中断，避免永远显示 running。"""
        ts = now_iso()
        with self._conn() as c:
            c.execute(
                "UPDATE tasks SET status='failed',finished_at=?,error='服务重启，任务被中断；未自动重放点击。' WHERE status IN ('running','cancel_requested')",
                (ts,),
            )

    def claim_next_task(self) -> dict | None:
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT * FROM tasks WHERE status='queued' ORDER BY created_at,rowid LIMIT 1").fetchone()
            if row is None:
                return None
            c.execute(
                "UPDATE tasks SET status='running',started_at=?,current_step='准备设备',progress=0 WHERE id=?",
                (now_iso(), row["id"]),
            )
            tid = row["id"]
        return self.get_task(tid)

    def _task_row(self, row) -> dict:
        d = dict(row)
        for k in ("payload", "result"):
            try:
                d[k] = json.loads(d[k]) if d[k] else ({} if k == "payload" else None)
            except Exception:
                d[k] = {} if k == "payload" else None
        d["cancel_requested"] = bool(d.get("cancel_requested"))
        return d

    def get_task(self, task_id: str, with_events: bool = False) -> dict | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if row is None:
                return None
            task = self._task_row(row)
            if with_events:
                task["events"] = self.list_events(task_id)
        return task

    def list_tasks(self, limit: int = 20) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM tasks ORDER BY created_at DESC,rowid DESC LIMIT ?", (int(limit),)).fetchall()
        return [self._task_row(r) for r in rows]

    def list_events(self, task_id: str, limit: int = 300) -> list[dict]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT id,ts,level,message,data FROM task_events WHERE task_id=? ORDER BY id LIMIT ?",
                (task_id, int(limit)),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["data"] = json.loads(d["data"])
            except Exception:
                d["data"] = {}
            out.append(d)
        return out

    def add_event(self, task_id: str, message: str, level: str = "info", data: dict | None = None):
        with self._conn() as c:
            c.execute(
                "INSERT INTO task_events(task_id,ts,level,message,data) VALUES(?,?,?,?,?)",
                (task_id, now_iso(), level, str(message), _json(data or {})),
            )

    def update_task(self, task_id: str, *, progress: float | None = None,
                    current_step: str | None = None, result: dict | None = None,
                    status: str | None = None, error: str | None = None, finished: bool = False):
        fields, values = [], []
        if progress is not None:
            fields.append("progress=?")
            values.append(max(0.0, min(100.0, float(progress))))
        if current_step is not None:
            fields.append("current_step=?")
            values.append(current_step)
        if result is not None:
            fields.append("result=?")
            values.append(_json(result))
        if status is not None:
            fields.append("status=?")
            values.append(status)
        if error is not None:
            fields.append("error=?")
            values.append(error)
        if finished:
            fields.append("finished_at=?")
            values.append(now_iso())
        if not fields:
            return
        values.append(task_id)
        with self._conn() as c:
            c.execute(f"UPDATE tasks SET {','.join(fields)} WHERE id=?", values)

    def cancel_task(self, task_id: str) -> dict:
        with self._conn() as c:
            row = c.execute("SELECT status FROM tasks WHERE id=?", (task_id,)).fetchone()
            if row is None:
                return {"ok": False, "error": "任务不存在"}
            status = row["status"]
            if status == "queued":
                c.execute(
                    "UPDATE tasks SET status='cancelled',cancel_requested=1,finished_at=?,current_step='已取消（尚未执行）' WHERE id=?",
                    (now_iso(), task_id),
                )
                c.execute("INSERT INTO task_events(task_id,ts,level,message) VALUES(?,?,?,?)",
                          (task_id, now_iso(), "warning", "排队任务已取消"))
                return {"ok": True, "status": "cancelled"}
            if status == "running":
                c.execute("UPDATE tasks SET cancel_requested=1,status='cancel_requested' WHERE id=?", (task_id,))
                c.execute("INSERT INTO task_events(task_id,ts,level,message) VALUES(?,?,?,?)",
                          (task_id, now_iso(), "warning", "收到取消请求：当前原子步骤完成后停止"))
                return {"ok": True, "status": "cancel_requested"}
            return {"ok": False, "error": f"任务已是终态 {status}"}

    def is_cancel_requested(self, task_id: str) -> bool:
        with self._conn() as c:
            row = c.execute("SELECT cancel_requested FROM tasks WHERE id=?", (task_id,)).fetchone()
        return bool(row and row["cancel_requested"])

    # -------------------------------------------------------------- coinfarm

    def start_coinfarm_run(self, task_id: str, rounds_requested: int):
        with self._conn() as c:
            c.execute(
                """INSERT OR REPLACE INTO coinfarm_runs
                   (task_id,status,started_at,rounds_requested,rounds_completed,data)
                   VALUES(?, 'running', ?, ?, 0, '{}')""",
                (task_id, now_iso(), int(rounds_requested)),
            )

    def update_coinfarm_run(self, task_id: str, **fields):
        allowed = {"status", "finished_at", "rounds_requested", "rounds_completed",
                   "coin_balance_before", "coin_balance_after", "coins_gained", "data", "error"}
        parts, values = [], []
        for k, v in fields.items():
            if k not in allowed:
                continue
            parts.append(f"{k}=?")
            values.append(_json(v) if k == "data" and not isinstance(v, str) else v)
        if not parts:
            return
        values.append(task_id)
        with self._conn() as c:
            c.execute(f"UPDATE coinfarm_runs SET {','.join(parts)} WHERE task_id=?", values)

    def latest_coinfarm_run(self):
        with self._conn() as c:
            row = c.execute("SELECT * FROM coinfarm_runs ORDER BY started_at DESC, rowid DESC LIMIT 1").fetchone()
        if row is None:
            return None
        d = dict(row)
        try:
            d["data"] = json.loads(d.get("data") or "{}")
        except Exception:
            d["data"] = {}
        d["elapsed_seconds"] = d["data"].get("elapsed_seconds")
        return d

    def list_coinfarm_runs(self, limit: int = 8):
        with self._conn() as c:
            rows = c.execute("SELECT * FROM coinfarm_runs ORDER BY started_at DESC, rowid DESC LIMIT ?", (int(limit),)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["data"] = json.loads(d.get("data") or "{}")
            except Exception:
                d["data"] = {}
            d["elapsed_seconds"] = d["data"].get("elapsed_seconds")
            out.append(d)
        return out

    # -------------------------------------------------------------- aggregate

    def recent_activity(self, limit: int = 30) -> list[dict]:
        with self._conn() as c:
            rows = c.execute(
                """SELECT e.id,e.task_id,e.ts,e.level,e.message,t.feature,t.action
                   FROM task_events e JOIN tasks t ON t.id=e.task_id
                   WHERE t.status IN ('running','cancel_requested') ORDER BY e.id DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def active_task(self) -> dict | None:
        with self._conn() as c:
            row = c.execute(
                "SELECT * FROM tasks WHERE status IN ('running','cancel_requested') ORDER BY started_at DESC LIMIT 1"
            ).fetchone()
            if row is None:
                row = c.execute("SELECT * FROM tasks WHERE status='queued' ORDER BY created_at LIMIT 1").fetchone()
        if row is None:
            return None
        t = self._task_row(row)
        t["events"] = self.list_events(t["id"])
        return t
