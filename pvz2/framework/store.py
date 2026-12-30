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
from datetime import datetime, timedelta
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
                CREATE TABLE IF NOT EXISTS adventure_plans (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    settings TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    completed_at TEXT
                );
                CREATE TABLE IF NOT EXISTS adventure_plan_steps (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    plan_id TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    priority INTEGER NOT NULL DEFAULT 2,
                    is_fallback INTEGER NOT NULL DEFAULT 0,
                    state TEXT NOT NULL DEFAULT 'planned',
                    run_id INTEGER,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_plan_steps_plan ON adventure_plan_steps(plan_id,state,id);
                CREATE TABLE IF NOT EXISTS adventure_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    plan_id TEXT,
                    step_id INTEGER,
                    item_id TEXT NOT NULL,
                    task_id TEXT,
                    source TEXT NOT NULL DEFAULT 'planner',
                    status TEXT NOT NULL DEFAULT 'starting',
                    started_at TEXT NOT NULL,
                    due_at TEXT NOT NULL,
                    duration_seconds INTEGER,
                    finished_at TEXT,
                    claimed_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    details TEXT NOT NULL DEFAULT '{}'
                );
                CREATE INDEX IF NOT EXISTS idx_adventure_runs_status ON adventure_runs(status,due_at);
                CREATE TABLE IF NOT EXISTS adventure_plan_templates (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    steps TEXT NOT NULL DEFAULT '[]',
                    settings TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS friend_like_runs (
                    task_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    local_date TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    liked INTEGER NOT NULL DEFAULT 0,
                    verification TEXT NOT NULL DEFAULT 'pending',
                    data TEXT NOT NULL DEFAULT '{}',
                    error TEXT
                );
                CREATE TABLE IF NOT EXISTS courtyard_runs (
                    task_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    local_date TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    play_coin INTEGER,
                    create_coin INTEGER,
                    verification TEXT NOT NULL DEFAULT 'pending',
                    data TEXT NOT NULL DEFAULT '{}',
                    error TEXT
                );
                """
            )
            task_columns = {r["name"] for r in c.execute("PRAGMA table_info(tasks)")}
            if "priority" not in task_columns:
                c.execute("ALTER TABLE tasks ADD COLUMN priority INTEGER NOT NULL DEFAULT 0")
            if "preempt_requested" not in task_columns:
                c.execute("ALTER TABLE tasks ADD COLUMN preempt_requested INTEGER NOT NULL DEFAULT 0")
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

    def mark_adventure_claimed(self, item_id: str, *, source="claim_verified", evidence=None,
                               observed_remaining_attempts: int | None = None) -> dict:
        """实机确认完成探险已领奖后写回最终状态，并释放一支小队。

        有剩余次数→available；最后一次领完→exhausted（“探险次数耗尽”）。
        也用于预测命中但屏幕实际已是available/exhausted的对账（可能已外部领取）。
        剩余次数优先用领取后同一实屏OCR值：跨日恢复次数后旧值-1可能是错的。
        只有OCR未读到才回退旧的本地减一；对已available且OCR值没变的情况幂等。
        """
        ts = now_iso()
        observed = None if observed_remaining_attempts is None else max(0, int(observed_remaining_attempts))
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            old = c.execute("SELECT * FROM adventure_states WHERE item_id=?", (item_id,)).fetchone()
            if old is None:
                raise KeyError(item_id)
            try:
                details = json.loads(old["details"] or "{}")
            except Exception:
                details = {}
            if old["status"] == "exhausted":
                # 耗尽已释放过小队，重试对账必须幂等，不能重复让空闲小队+1。
                return {"item_id": item_id, "changed": False, "already_available": False,
                        "already_exhausted": True, "remaining_attempts": 0, "remaining_attempts_source": "already_terminal"}
            if old["status"] == "available":
                if observed is not None and observed != old["remaining_attempts"]:
                    final_status = "exhausted" if observed == 0 else "available"
                    details["last_claimed_estimate"] = {
                        "at": ts, "after_status": final_status, "remaining_attempts": observed,
                        "remaining_attempts_source": "screen_ocr", "evidence": evidence or {}, "source": source,
                    }
                    c.execute(
                        """UPDATE adventure_states SET status=?,remaining_attempts=?,observed_at=?,source=?,details=?
                           WHERE item_id=?""", (final_status, observed, ts, source, _json(details), item_id),
                    )
                    c.execute(
                        "INSERT INTO app_state(key,value) VALUES('last_sync',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (_json({"at": ts, "source": source}),),
                    )
                    return {"item_id": item_id, "changed": True, "already_available": True,
                            "status": final_status, "remaining_attempts": observed, "remaining_attempts_source": "screen_ocr"}
                return {"item_id": item_id, "changed": False, "already_available": True,
                        "remaining_attempts": old["remaining_attempts"]}
            if observed is not None:
                attempts = observed
                attempts_source = "screen_ocr"
            else:
                attempts = old["remaining_attempts"]
                attempts_source = "local_decrement_fallback"
                if old["status"] in ("exploring", "completed") and attempts is not None and attempts > 0:
                    # OCR不可用时的保守回退。到期扫描会再用实屏数字纠正，绝不把它充当已验证读数。
                    attempts -= 1
            total_row = c.execute("SELECT value FROM app_state WHERE key='total_squads'").fetchone()
            total_n = int(total_row["value"]) if total_row else 4
            idle_row = c.execute("SELECT value FROM app_state WHERE key='idle_squads'").fetchone()
            idle = min(total_n, int(idle_row["value"]) + 1) if idle_row else 0
            final_status = "exhausted" if attempts == 0 else "available"
            details["last_claimed_estimate"] = {
                "at": ts, "after_status": final_status, "remaining_attempts": attempts,
                "remaining_attempts_source": attempts_source,
                "evidence": evidence or {}, "source": source,
            }
            c.execute(
                """UPDATE adventure_states SET status=?,remaining_attempts=?,observed_at=?,source=?,details=?
                   WHERE item_id=?""",
                (final_status, attempts, ts, source, _json(details), item_id),
            )
            c.execute("UPDATE app_state SET value=? WHERE key='idle_squads'", (str(idle),))
            c.execute(
                "INSERT INTO app_state(key,value) VALUES('last_sync',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (_json({"at": ts, "source": source}),),
            )
        return {"item_id": item_id, "changed": True, "already_available": False,
                "status": final_status, "remaining_attempts": attempts, "idle_squads": idle,
                "remaining_attempts_source": attempts_source}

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

    # ----------------------------------------------------------- friend likes

    def start_friend_like_run(self, task_id: str, local_date: str):
        with self._conn() as c:
            c.execute(
                """INSERT OR REPLACE INTO friend_like_runs
                   (task_id,status,local_date,started_at,liked,verification,data)
                   VALUES(?, 'running', ?, ?, 0, 'pending', '{}')""",
                (task_id, local_date, now_iso()),
            )

    def update_friend_like_run(self, task_id: str, **fields):
        allowed = {"status", "finished_at", "liked", "verification", "data", "error"}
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
            c.execute(f"UPDATE friend_like_runs SET {','.join(parts)} WHERE task_id=?", values)

    def _friend_like_row(self, row):
        d = dict(row)
        d["liked"] = bool(d.get("liked"))
        try:
            d["data"] = json.loads(d.get("data") or "{}")
        except Exception:
            d["data"] = {}
        return d

    def latest_friend_like_run(self):
        with self._conn() as c:
            row = c.execute("SELECT * FROM friend_like_runs ORDER BY started_at DESC, rowid DESC LIMIT 1").fetchone()
        return self._friend_like_row(row) if row else None

    def list_friend_like_runs(self, limit: int = 8):
        with self._conn() as c:
            rows = c.execute("SELECT * FROM friend_like_runs ORDER BY started_at DESC, rowid DESC LIMIT ?", (int(limit),)).fetchall()
        return [self._friend_like_row(r) for r in rows]

    def friend_like_done_today(self, local_date: str) -> bool:
        """确认当日已点赞或已发出点击但待人工确认后，同日不重复点。纯前置失败可重试。"""
        with self._conn() as c:
            row = c.execute(
                "SELECT 1 FROM friend_like_runs WHERE local_date=? AND status IN ('verified_liked','already_liked','uncertain') LIMIT 1",
                (local_date,),
            ).fetchone()
        return row is not None

    # ------------------------------------------------------- creative courtyard

    def start_courtyard_run(self, task_id: str, local_date: str):
        with self._conn() as c:
            c.execute(
                """INSERT OR REPLACE INTO courtyard_runs
                   (task_id,status,local_date,started_at,play_coin,create_coin,verification,data)
                   VALUES(?, 'running', ?, ?, NULL, NULL, 'pending', '{}')""",
                (task_id, local_date, now_iso()),
            )

    def update_courtyard_run(self, task_id: str, **fields):
        allowed = {"status", "finished_at", "play_coin", "create_coin", "verification", "data", "error"}
        parts, values = [], []
        for k, v in fields.items():
            if k in allowed:
                parts.append(f"{k}=?")
                values.append(_json(v) if k == "data" and not isinstance(v, str) else v)
        if not parts:
            return
        values.append(task_id)
        with self._conn() as c:
            c.execute(f"UPDATE courtyard_runs SET {','.join(parts)} WHERE task_id=?", values)

    def _courtyard_row(self, row):
        d = dict(row)
        try:
            d["data"] = json.loads(d.get("data") or "{}")
        except Exception:
            d["data"] = {}
        return d

    def latest_courtyard_run(self):
        with self._conn() as c:
            row = c.execute("SELECT * FROM courtyard_runs ORDER BY started_at DESC, rowid DESC LIMIT 1").fetchone()
        return self._courtyard_row(row) if row else None

    def list_courtyard_runs(self, limit: int = 8):
        with self._conn() as c:
            rows = c.execute(
                "SELECT * FROM courtyard_runs ORDER BY started_at DESC, rowid DESC LIMIT ?", (int(limit),)
            ).fetchall()
        return [self._courtyard_row(r) for r in rows]

    # -------------------------------------------------------------- tasks

    def create_task(self, feature: str, action: str, payload: dict | None = None, *, priority: int = 0) -> dict:
        task = {
            "id": uuid.uuid4().hex[:12],
            "feature": feature,
            "action": action,
            "payload": payload or {},
            "status": "queued",
            "progress": 0,
            "current_step": "排队等待设备",
            "created_at": now_iso(),
            "priority": int(priority),
        }
        with self._conn() as c:
            c.execute(
                """INSERT INTO tasks(id,feature,action,payload,status,progress,current_step,created_at,priority)
                   VALUES(:id,:feature,:action,:payload,'queued',0,:current_step,:created_at,:priority)""",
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
            row = c.execute("SELECT * FROM tasks WHERE status='queued' ORDER BY priority DESC,created_at,rowid LIMIT 1").fetchone()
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
        d["preempt_requested"] = bool(d.get("preempt_requested", 0))
        d["priority"] = int(d.get("priority") or 0)
        return d

    def get_task(self, task_id: str, with_events: bool = False, events_limit: int | None = None,
                 before_event_id: int | None = None, after_event_id: int | None = None) -> dict | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if row is None:
                return None
            task = self._task_row(row)
            if with_events:
                task["events"] = self.list_events(
                    task_id, limit=events_limit, before_id=before_event_id, after_id=after_event_id,
                )
                task["event_count"] = self.count_events(task_id)
        return task

    def list_tasks(self, limit: int = 20) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM tasks ORDER BY created_at DESC,rowid DESC LIMIT ?", (int(limit),)).fetchall()
        return [self._task_row(r) for r in rows]

    def list_task_summaries(self, limit: int = 100, offset: int = 0, feature: str | None = None) -> list[dict]:
        """轻量任务目录：不携带庞大的 payload/result，可供执行流水列表使用。"""
        where, params = "", []
        if feature:
            where, params = "WHERE t.feature=?", [feature]
        params.extend([int(limit), int(offset)])
        with self._conn() as c:
            rows = c.execute(
                f"""SELECT t.id,t.feature,t.action,t.status,t.progress,t.current_step,
                           t.created_at,t.started_at,t.finished_at,t.error,t.cancel_requested,
                           (SELECT COUNT(*) FROM task_events e WHERE e.task_id=t.id) AS event_count
                    FROM tasks t {where}
                    ORDER BY t.created_at DESC,t.rowid DESC LIMIT ? OFFSET ?""",
                params,
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["cancel_requested"] = bool(d.get("cancel_requested"))
            out.append(d)
        return out

    def count_tasks(self, feature: str | None = None) -> int:
        with self._conn() as c:
            if feature:
                row = c.execute("SELECT COUNT(*) FROM tasks WHERE feature=?", (feature,)).fetchone()
            else:
                row = c.execute("SELECT COUNT(*) FROM tasks").fetchone()
        return int(row[0])

    def list_events(self, task_id: str, limit: int | None = None,
                    before_id: int | None = None, after_id: int | None = None) -> list[dict]:
        """按时间正序读取任务事件。

        不传 limit 时返回全部事件；before_id 用于向前翻页，after_id 用于实时增量读取。
        两个游标均为任务事件的整数主键（task_events.id）。
        """
        where, params = "task_id=?", [task_id]
        order, lim = "id ASC", None
        if before_id is not None:
            where += " AND id<?"
            params.append(int(before_id))
            order, lim = "id DESC", limit
        elif after_id is not None:
            where += " AND id>?"
            params.append(int(after_id))
            lim = limit
        elif limit is not None:
            lim = int(limit)
        sql_limit = ""
        if lim is not None:
            sql_limit = " LIMIT ?"
            params.append(int(lim))
        with self._conn() as c:
            rows = c.execute(
                f"SELECT id,ts,level,message,data FROM task_events WHERE {where} ORDER BY {order}{sql_limit}",
                params,
            ).fetchall()
        if order == "id DESC":
            rows = list(reversed(rows))
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["data"] = json.loads(d["data"])
            except Exception:
                d["data"] = {}
            out.append(d)
        return out

    def list_recent_events(self, task_id: str, limit: int = 300) -> list[dict]:
        """只取最后 N 条事件并按时间正序返回，保证长任务的实时监控仍在最新进度。"""
        with self._conn() as c:
            rows = c.execute(
                "SELECT id,ts,level,message,data FROM task_events WHERE task_id=? ORDER BY id DESC LIMIT ?",
                (task_id, int(limit)),
            ).fetchall()
        out = []
        for r in reversed(rows):
            d = dict(r)
            try:
                d["data"] = json.loads(d["data"])
            except Exception:
                d["data"] = {}
            out.append(d)
        return out

    def count_events(self, task_id: str, before_id: int | None = None, after_id: int | None = None) -> int:
        where, params = "task_id=?", [task_id]
        if before_id is not None:
            where += " AND id<?"
            params.append(int(before_id))
        if after_id is not None:
            where += " AND id>?"
            params.append(int(after_id))
        with self._conn() as c:
            row = c.execute(f"SELECT COUNT(*) FROM task_events WHERE {where}", params).fetchone()
        return int(row[0])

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
                    "UPDATE tasks SET status='cancelled',cancel_requested=1,preempt_requested=0,finished_at=?,current_step='已取消（尚未执行）' WHERE id=?",
                    (now_iso(), task_id),
                )
                c.execute("INSERT INTO task_events(task_id,ts,level,message) VALUES(?,?,?,?)",
                          (task_id, now_iso(), "warning", "排队任务已取消"))
                return {"ok": True, "status": "cancelled"}
            if status == "running":
                c.execute("UPDATE tasks SET cancel_requested=1,preempt_requested=0,status='cancel_requested' WHERE id=?", (task_id,))
                c.execute("INSERT INTO task_events(task_id,ts,level,message) VALUES(?,?,?,?)",
                          (task_id, now_iso(), "warning", "收到取消请求：当前原子步骤完成后停止"))
                return {"ok": True, "status": "cancel_requested"}
            return {"ok": False, "error": f"任务已是终态 {status}"}

    def is_cancel_requested(self, task_id: str) -> bool:
        with self._conn() as c:
            row = c.execute("SELECT cancel_requested FROM tasks WHERE id=?", (task_id,)).fetchone()
        return bool(row and row["cancel_requested"])

    def is_preempt_requested(self, task_id: str) -> bool:
        with self._conn() as c:
            row = c.execute("SELECT preempt_requested FROM tasks WHERE id=?", (task_id,)).fetchone()
        return bool(row and row["preempt_requested"])

    def request_preemption(self, task_id: str, reason: str) -> dict:
        """调度器到期抢占：与用户取消共用协作停止位，但单独标记原因。"""
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT status,preempt_requested FROM tasks WHERE id=?", (task_id,)).fetchone()
            if row is None:
                return {"ok": False, "error": "任务不存在"}
            if row["status"] not in ("running", "cancel_requested"):
                return {"ok": False, "error": f"任务当前状态 {row['status']} 不能抢占"}
            if row["preempt_requested"]:
                return {"ok": True, "already": True, "status": row["status"]}
            if row["status"] == "cancel_requested":
                return {"ok": False, "error": "用户已请求停止，不再抢占续跑"}
            new_status = "cancel_requested"
            c.execute("UPDATE tasks SET cancel_requested=1,preempt_requested=1,status=? WHERE id=?", (new_status, task_id))
            c.execute("INSERT INTO task_events(task_id,ts,level,message) VALUES(?,?,?,?)",
                      (task_id, now_iso(), "warning", reason))
        return {"ok": True, "status": new_status}

    # ---------------------------------------------------- adventure planning

    def _plan_row(self, row):
        d = dict(row)
        try:
            d["settings"] = json.loads(d.get("settings") or "{}")
        except Exception:
            d["settings"] = {}
        return d

    def _plan_step_row(self, row):
        d = dict(row)
        d["priority"] = int(d.get("priority", 2))
        d["is_fallback"] = bool(d.get("is_fallback"))
        item = next((x for x in self.catalog["items"] if x["id"] == d["item_id"]), None)
        if item:
            d.update(name=item.get("name"), title=item.get("title"),
                     duration_seconds=item.get("duration_seconds"), duration=item.get("duration"))
        return d

    def _run_row(self, row):
        d = dict(row)
        try:
            d["details"] = json.loads(d.get("details") or "{}")
        except Exception:
            d["details"] = {}
        return d

    def current_adventure_plan(self, include_finished=False):
        with self._conn() as c:
            rows = c.execute("SELECT * FROM adventure_plans ORDER BY updated_at DESC,rowid DESC").fetchall()
        for row in rows:
            plan = self._plan_row(row)
            if include_finished or plan["status"] in ("planning", "active", "paused", "needs_attention"):
                plan["steps"] = self.list_adventure_plan_steps(plan["id"])
                return plan
        return self._plan_row(rows[0]) if rows and include_finished else None

    def list_adventure_plan_steps(self, plan_id: str, state: str | None = None):
        with self._conn() as c:
            if state is None:
                rows = c.execute("SELECT * FROM adventure_plan_steps WHERE plan_id=? ORDER BY id", (plan_id,)).fetchall()
            else:
                rows = c.execute("SELECT * FROM adventure_plan_steps WHERE plan_id=? AND state=? ORDER BY id", (plan_id, state)).fetchall()
        return [self._plan_step_row(r) for r in rows]

    def save_adventure_plan(self, steps: list[dict], *, name: str | None = None, settings: dict | None = None):
        """保存可编辑的planned步骤。active/completed步骤及已有运行不因重新排序被删改。"""
        ts = now_iso()
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT * FROM adventure_plans WHERE status IN ('planning','active','paused','needs_attention') ORDER BY updated_at DESC,rowid DESC LIMIT 1").fetchone()
            if row is None:
                pid = "plan-" + uuid.uuid4().hex[:10]
                c.execute("INSERT INTO adventure_plans(id,name,status,settings,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                          (pid, name or datetime.now().astimezone().strftime("%m月%d日探险计划"), "planning", _json(settings or {}), ts, ts))
            else:
                pid = row["id"]
                merged = self._plan_row(row)["settings"]
                merged.update(settings or {})
                new_status = "planning" if row["status"] == "needs_attention" else row["status"]
                c.execute("UPDATE adventure_plans SET name=?,settings=?,status=?,updated_at=? WHERE id=?",
                          (name or row["name"], _json(merged), new_status, ts, pid))
            c.execute("DELETE FROM adventure_plan_steps WHERE plan_id=? AND state='planned'", (pid,))
            for s in steps:
                c.execute(
                    """INSERT INTO adventure_plan_steps(plan_id,item_id,priority,is_fallback,state,created_at,updated_at)
                       VALUES(?,?,?,?, 'planned',?,?)""",
                    (pid, s["item_id"], int(s.get("priority", 2)), int(bool(s.get("is_fallback"))), ts, ts),
                )
        return self.current_adventure_plan()

    def set_adventure_plan_status(self, status: str, *, plan_id: str | None = None, error: str | None = None):
        ts = now_iso()
        with self._conn() as c:
            plan = (self._plan_row(c.execute("SELECT * FROM adventure_plans WHERE id=?", (plan_id,)).fetchone())
                    if plan_id else self.current_adventure_plan())
            if not plan:
                raise KeyError("当前没有探险计划")
            settings = plan["settings"]
            if error is not None:
                settings["last_error"] = error
            elif status == "active":
                settings.pop("last_error", None)
            completed = ts if status == "completed" else plan.get("completed_at")
            c.execute("UPDATE adventure_plans SET status=?,settings=?,updated_at=?,completed_at=? WHERE id=?",
                      (status, _json(settings), ts, completed, plan["id"]))
            if status == "cancelled":
                c.execute("UPDATE adventure_plan_steps SET state='cancelled',updated_at=? WHERE plan_id=? AND state='planned'", (ts, plan["id"]))
            elif status == "paused":
                # 暂停只阻止新派发，不取消已出发/待领取的探险。
                pass
        # 终态(cancelled/completed)也要返回刚才更新的计划，不能只查“当前开放计划”。
        with self._conn() as c:
            row = c.execute("SELECT * FROM adventure_plans WHERE id=?", (plan["id"],)).fetchone()
        result = self._plan_row(row)
        result["steps"] = self.list_adventure_plan_steps(plan["id"])
        return result

    def create_adventure_run(self, *, plan_id: str | None, step_id: int | None, item_id: str,
                             started_at: str, duration_seconds: int, task_id: str | None = None,
                             status: str = "exploring", details: dict | None = None, source: str = "planner"):
        start = datetime.fromisoformat(started_at)
        due = (start + timedelta(seconds=int(duration_seconds))).isoformat(timespec="seconds")
        ts = now_iso()
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            cur = c.execute(
                """INSERT INTO adventure_runs(plan_id,step_id,item_id,task_id,source,status,started_at,due_at,duration_seconds,created_at,updated_at,details)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (plan_id, step_id, item_id, task_id, source, status, started_at, due, int(duration_seconds), ts, ts, _json(details or {})),
            )
            rid = cur.lastrowid
            if step_id is not None:
                c.execute("UPDATE adventure_plan_steps SET state='active',run_id=?,updated_at=? WHERE id=?", (rid, ts, step_id))
        with self._conn() as c:
            return self._run_row(c.execute("SELECT * FROM adventure_runs WHERE id=?", (rid,)).fetchone())

    def update_adventure_run(self, run_id: int, **fields):
        allowed = {"status", "due_at", "finished_at", "claimed_at", "started_at", "duration_seconds", "task_id", "details"}
        parts, values = [], []
        for k, v in fields.items():
            if k not in allowed:
                continue
            if k == "details" and not isinstance(v, str):
                v = _json(v)
            parts.append(f"{k}=?")
            values.append(v)
        if not parts:
            return None
        parts.append("updated_at=?")
        values.append(now_iso())
        values.append(run_id)
        with self._conn() as c:
            c.execute(f"UPDATE adventure_runs SET {','.join(parts)} WHERE id=?", values)
            row = c.execute("SELECT * FROM adventure_runs WHERE id=?", (run_id,)).fetchone()
            if row is not None and fields.get("status") in ("claimed", "reconciled", "failed", "cancelled"):
                step_state = "done" if fields.get("status") in ("claimed", "reconciled") else ("planned" if fields.get("status") == "failed" else "cancelled")
                # failed运行（如启动失败/领取重试耗尽）把该步骤放回待命，允许恢复计划后重试；claimed则完成。
                c.execute("UPDATE adventure_plan_steps SET state=?,updated_at=? WHERE run_id=? AND state='active'",
                          (step_state, now_iso(), run_id))
        return self._run_row(row) if row else None

    def active_adventure_runs(self, plan_id: str | None = None):
        with self._conn() as c:
            if plan_id:
                rows = c.execute("SELECT * FROM adventure_runs WHERE plan_id=? AND status IN ('starting','exploring','due','claiming') ORDER BY due_at,id", (plan_id,)).fetchall()
            else:
                rows = c.execute("SELECT * FROM adventure_runs WHERE status IN ('starting','exploring','due','claiming') ORDER BY due_at,id").fetchall()
        return [self._run_row(r) for r in rows]

    def reconcile_adventure_runs(self, *, item_ids: list[str] | None = None, states: dict | None = None) -> list[dict]:
        """以最新真实界面状态关闭已结束但未回写的运行，释放同植物预留。

        典型：计划派出后由玩家在游戏里手动领奖，adventure_states已available/次数已恢复，
        但adventure_runs仍exploring。若不关闭，validate_plan_steps会把旧run当进行中扣光次数。
        只有确定性的 available/exhausted 才关闭；unknown/locked不擅自对账。
        """
        observed = states or self.adventure_state_map()
        wanted = set(item_ids) if item_ids else None
        ts = now_iso()
        changed: list[dict] = []
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            rows = c.execute(
                "SELECT * FROM adventure_runs WHERE status IN ('starting','exploring','due','claiming') ORDER BY id"
            ).fetchall()
            for raw in rows:
                r = dict(raw)
                if wanted is not None and r["item_id"] not in wanted:
                    continue
                state = observed.get(r["item_id"]) or {}
                state_status = state.get("status")
                if state_status not in ("available", "exhausted"):
                    continue
                try:
                    details = json.loads(r.get("details") or "{}")
                except Exception:
                    details = {}
                details["reconciled_from_screen"] = {
                    "at": ts, "reason": "screen_shows_run_no_longer_active", "state_status": state_status,
                    "screen_remaining_attempts": state.get("remaining_attempts"), "observed_at": state.get("observed_at"),
                }
                c.execute(
                    "UPDATE adventure_runs SET status='reconciled',finished_at=?,updated_at=?,details=? WHERE id=?",
                    (ts, ts, _json(details), r["id"]),
                )
                if r.get("step_id") is not None:
                    c.execute(
                        "UPDATE adventure_plan_steps SET state='done',updated_at=? WHERE id=? AND run_id=? AND state='active'",
                        (ts, r["step_id"], r["id"]),
                    )
                changed.append({"run_id": r["id"], "plan_id": r.get("plan_id"), "item_id": r["item_id"],
                                "from": r["status"], "to": "reconciled", "screen_status": state_status,
                                "remaining_attempts": state.get("remaining_attempts")})
        return changed

    def list_adventure_runs(self, limit: int = 40):
        with self._conn() as c:
            rows = c.execute("SELECT * FROM adventure_runs ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
        return [self._run_row(r) for r in rows]

    # ------------------------------------------------ reusable daily templates

    def _template_row(self, row):
        d = dict(row)
        try:
            d["steps"] = json.loads(d.get("steps") or "[]")
        except Exception:
            d["steps"] = []
        try:
            d["settings"] = json.loads(d.get("settings") or "{}")
        except Exception:
            d["settings"] = {}
        return d

    def list_adventure_plan_templates(self) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM adventure_plan_templates ORDER BY name COLLATE NOCASE,updated_at DESC").fetchall()
        return [self._template_row(r) for r in rows]

    def get_adventure_plan_template(self, template_id: str):
        with self._conn() as c:
            row = c.execute("SELECT * FROM adventure_plan_templates WHERE id=?", (template_id,)).fetchone()
        return self._template_row(row) if row else None

    def save_adventure_plan_template(self, *, name: str, steps: list[dict], settings: dict,
                                     template_id: str | None = None) -> dict:
        ts = now_iso()
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            if template_id:
                old = c.execute("SELECT id FROM adventure_plan_templates WHERE id=?", (template_id,)).fetchone()
                if old is None:
                    raise KeyError("模板不存在或已删除")
                c.execute("UPDATE adventure_plan_templates SET name=?,steps=?,settings=?,updated_at=? WHERE id=?",
                          (name, _json(steps), _json(settings), ts, template_id))
                tid = template_id
            else:
                tid = "tpl-" + uuid.uuid4().hex[:10]
                c.execute("INSERT INTO adventure_plan_templates(id,name,steps,settings,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                          (tid, name, _json(steps), _json(settings), ts, ts))
        return self.get_adventure_plan_template(tid)

    def delete_adventure_plan_template(self, template_id: str) -> bool:
        with self._conn() as c:
            cur = c.execute("DELETE FROM adventure_plan_templates WHERE id=?", (template_id,))
        return cur.rowcount > 0

    def get_planner_state(self) -> dict:
        try:
            value = json.loads(self.get_meta("adventure_planner_state", "{}") or "{}")
            return value if isinstance(value, dict) else {}
        except Exception:
            return {}

    def set_planner_state(self, **changes):
        state = self.get_planner_state()
        state.update(changes)
        state["updated_at"] = now_iso()
        self.set_meta("adventure_planner_state", _json(state))
        return state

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
        # 概览用于实时监控，必须返回“最近”窗口而不是最早的 300 条。
        # 否则长任务循环到 20 多轮后，右侧流水会永远停在旧进度。
        t["event_count"] = self.count_events(t["id"])
        t["events"] = self.list_recent_events(t["id"], limit=300)
        t["events_limited"] = t["event_count"] > len(t["events"])
        t["events_showing"] = len(t["events"])
        return t
