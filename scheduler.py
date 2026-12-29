"""常駐Coreから呼び出す安全な軽量スケジューラ。"""

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

from config import CORE_LOG_FILE
from db import get_connection
from logging_setup import get_logger
from operation_dispatcher import SUPPORTED_OPERATIONS

logger = get_logger(__name__, log_file=CORE_LOG_FILE)


def schedule_task(
    name: str,
    operation: str,
    interval_sec: int,
    request: Dict[str, Any] | None = None,
) -> str:
    if not isinstance(name, str) or not name.strip():
        raise ValueError("タスク名が必要です。")
    if isinstance(interval_sec, bool) or not isinstance(interval_sec, int) or interval_sec < 1:
        raise ValueError("タスク名と正の実行間隔が必要です。")
    if operation not in SUPPORTED_OPERATIONS:
        raise ValueError("許可されていない操作はスケジュールできません。")
    if request is not None and not isinstance(request, dict):
        raise ValueError("タスクのrequestはオブジェクトである必要があります。")
    normalized_name = name.strip()
    normalized_request = request or {}
    request_json = json.dumps(
        normalized_request,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    now = datetime.now(timezone.utc).isoformat()

    with get_connection() as conn:
        # Serialize duplicate checks with inserts across UI/Core processes.
        conn.execute("BEGIN IMMEDIATE")
        existing_tasks = conn.execute(
            "SELECT task_id, request_json FROM scheduled_tasks "
            "WHERE enabled = 1 AND name = ? AND operation = ? AND interval_sec = ?",
            (normalized_name, operation, interval_sec),
        ).fetchall()
        for existing in existing_tasks:
            try:
                existing_request = json.loads(existing["request_json"] or "{}")
            except json.JSONDecodeError:
                continue
            if existing_request == normalized_request:
                return existing["task_id"]

        task_id = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO scheduled_tasks "
            "(task_id, name, operation, request_json, interval_sec, next_run_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (task_id, normalized_name, operation, request_json, interval_sec, now),
        )
    return task_id


def list_due_tasks() -> List[dict]:
    """Claim overdue tasks once, coalesce duplicates, and skip missed intervals."""
    due_at = datetime.now(timezone.utc)
    now = due_at.isoformat()
    tasks_by_signature = {}
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            "SELECT task_id, name, operation, request_json, interval_sec, next_run_at FROM scheduled_tasks "
            "WHERE enabled = 1 ORDER BY next_run_at, created_at, task_id",
        ).fetchall()
        for row in rows:
            try:
                request = json.loads(row["request_json"] or "{}")
            except json.JSONDecodeError:
                conn.execute(
                    "UPDATE scheduled_tasks SET enabled = 0 WHERE task_id = ?",
                    (row["task_id"],),
                )
                logger.error(
                    "不正なrequest_jsonを持つスケジュールタスクを無効化しました（task_id=%s）。",
                    row["task_id"],
                )
                continue

            signature = (
                row["name"],
                row["operation"],
                row["interval_sec"],
                json.dumps(request, ensure_ascii=False, sort_keys=True),
            )
            tasks_by_signature.setdefault(signature, []).append((row, request))

        due_tasks = []
        for signature, duplicate_rows in tasks_by_signature.items():
            due_rows = [
                (row, request)
                for row, request in duplicate_rows
                if row["next_run_at"] <= now
            ]
            if not due_rows:
                continue

            next_run = (due_at + timedelta(seconds=signature[2])).isoformat()
            task_ids = [row["task_id"] for row, _ in duplicate_rows]
            placeholders = ",".join("?" for _ in task_ids)
            conn.execute(
                f"UPDATE scheduled_tasks SET next_run_at = ? WHERE task_id IN ({placeholders})",
                [next_run, *task_ids],
            )
            chosen_row, request = due_rows[0]
            item = dict(chosen_row)
            item.pop("request_json", None)
            item["request"] = request
            due_tasks.append(item)
            if len(duplicate_rows) > 1:
                logger.warning(
                    "重複する有効スケジュール%d件を1回にまとめました（task_id=%s）。",
                    len(duplicate_rows),
                    chosen_row["task_id"],
                )
    return due_tasks


def set_task_enabled(task_id: str, enabled: bool) -> bool:
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        task = conn.execute(
            "SELECT name, operation, request_json, interval_sec FROM scheduled_tasks WHERE task_id = ?",
            (task_id,),
        ).fetchone()
        if task is None:
            return False
        if enabled:
            current_request = json.loads(task["request_json"] or "{}")
            active_tasks = conn.execute(
                "SELECT request_json FROM scheduled_tasks "
                "WHERE enabled = 1 AND name = ? AND operation = ? AND interval_sec = ? AND task_id != ?",
                (task["name"], task["operation"], task["interval_sec"], task_id),
            ).fetchall()
            for active in active_tasks:
                try:
                    if json.loads(active["request_json"] or "{}") == current_request:
                        raise ValueError("同じ内容の有効なタスクがすでに登録されています。")
                except json.JSONDecodeError:
                    continue
        cursor = conn.execute(
            "UPDATE scheduled_tasks SET enabled = ? WHERE task_id = ?",
            (1 if enabled else 0, task_id),
        )
    return cursor.rowcount == 1


def delete_task(task_id: str) -> bool:
    with get_connection() as conn:
        cursor = conn.execute("DELETE FROM scheduled_tasks WHERE task_id = ?", (task_id,))
    return cursor.rowcount == 1
