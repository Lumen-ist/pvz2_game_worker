"""单设备串行任务执行器。

ADB 点击不能并发：同一时刻只允许一个任务碰MuMu。所有任务经 SQLite 队列串行执行，
每一步把进度/日志写回数据库，网页轮询即可实时显示。服务重启后未完成任务不会自动重放。
"""

from __future__ import annotations

import threading
import time
import traceback
from typing import Callable

from .store import Store


class TaskCancelled(Exception):
    pass


class TaskRuntime:
    def __init__(self, store: Store, task: dict, logger: Callable | None = None):
        self.store = store
        self.task = task
        self.task_id = task["id"]
        self.task_logger = logger

    @property
    def payload(self) -> dict:
        return self.task.get("payload") or {}

    def log(self, message: str, level: str = "info", data: dict | None = None):
        self.store.add_event(self.task_id, str(message), level=level, data=data)
        if self.task_logger:
            try:
                self.task_logger(f"[{self.task['feature']}.{self.task['action']}#{self.task_id}] {message}")
            except Exception:
                pass

    def progress(self, percent: float, step: str | None = None):
        self.store.update_task(self.task_id, progress=percent, current_step=step)

    def check_cancel(self):
        if self.store.is_cancel_requested(self.task_id):
            raise TaskCancelled("用户请求停止；已保留当前真实游戏状态，不自动回滚已完成的探险。")


class TaskWorker:
    def __init__(self, store: Store, dispatcher: Callable[[dict, TaskRuntime], dict | None], logger: Callable | None = None):
        self.store = store
        self.dispatcher = dispatcher
        self.logger = logger
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self.store.recover_orphans()
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="pvz-task-worker", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 3.0):
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=timeout)

    def wake(self):
        self._wake.set()

    def _loop(self):
        while not self._stop.is_set():
            try:
                task = self.store.claim_next_task()
            except Exception:
                if self.logger:
                    self.logger("worker claim failed: " + traceback.format_exc(limit=2))
                time.sleep(0.5)
                continue
            if task is None:
                self._wake.wait(timeout=0.4)
                self._wake.clear()
                continue
            self._run(task)

    def _run(self, task: dict):
        rt = TaskRuntime(self.store, task, self.logger)
        t0 = time.monotonic()
        try:
            rt.check_cancel()
            result = self.dispatcher(task, rt) or {}
            if self.store.is_cancel_requested(task["id"]):
                if (task.get("feature") == "coinfarm" and isinstance(result, dict)
                        and result.get("stopped_by_user")):
                    # 金币控制器已在安全点暂停并返回地图；这是正常“已停止”，不是异常取消。
                    elapsed = round(time.monotonic() - t0, 2)
                    result.setdefault("elapsed_seconds", elapsed)
                    completed = int(result.get("completed_rounds") or 0)
                    gained = result.get("coins_gained")
                    gain_text = f"{gained:+}" if isinstance(gained, (int, float)) else "未知"
                    self.store.update_task(
                        task["id"], status="stopped", progress=100, current_step="已停止",
                        result=result, error="", finished=True,
                    )
                    rt.log(
                        f"任务已按用户请求安全停止：已完成 {completed} 轮，金币 {gain_text}",
                        level="success", data=result,
                    )
                    return
                stopped = TaskCancelled("任务在收尾阶段收到取消请求；已停止后续动作。")
                stopped.result = result  # 协作式安全收尾的摘要照常留给控制台/审计。
                raise stopped
            elapsed = round(time.monotonic() - t0, 2)
            result.setdefault("elapsed_seconds", elapsed)
            self.store.update_task(task["id"], status="succeeded", progress=100, current_step="已完成",
                                   result=result, error="", finished=True)
            rt.log(f"任务完成，用时 {elapsed:.1f} 秒", level="success", data=result)
        except TaskCancelled as exc:
            elapsed = round(time.monotonic() - t0, 2)
            partial = getattr(exc, "result", None)
            result = dict(partial) if isinstance(partial, dict) else {}
            result.setdefault("elapsed_seconds", elapsed)
            self.store.update_task(task["id"], status="cancelled", current_step="已取消",
                                   error=str(exc), result=result, finished=True)
            rt.log(str(exc), level="warning")
        except Exception as exc:
            elapsed = round(time.monotonic() - t0, 2)
            msg = str(exc) or exc.__class__.__name__
            partial = getattr(exc, "partial_result", None)
            result = dict(partial) if isinstance(partial, dict) else {}
            result.setdefault("elapsed_seconds", elapsed)
            self.store.update_task(task["id"], status="failed", current_step="失败",
                                   error=msg, result=result, finished=True)
            rt.log(f"失败：{msg}", level="error")
            if self.logger:
                self.logger(f"task {task['id']} failed:\n{traceback.format_exc()}")
