"""操作履歴・確認・スケジューラのテスト。"""

import config
import db
import pytest
from operation_store import (
    claim_confirmation,
    cancel_confirmation,
    create_confirmation,
    create_operation,
    finish_operation,
    list_operations,
    resolve_confirmation,
)
from scheduler import list_due_tasks, schedule_task, set_task_enabled


def test_operation_lifecycle_and_confirmation(tmp_path, monkeypatch):
    database_path = str(tmp_path / "operations.db")
    monkeypatch.setattr(config, "DB_PATH", database_path)
    monkeypatch.setattr(db, "DB_PATH", database_path)
    db.init_db()

    operation_id = create_operation("test", {"value": "x"}, "running")
    finish_operation(operation_id, "succeeded", {"ok": True})
    assert list_operations()[0]["operation_id"] == operation_id
    assert list_operations()[0]["status"] == "succeeded"

    confirmation_id = create_confirmation("test", {"value": "x"})
    assert resolve_confirmation(confirmation_id, True) is True
    assert claim_confirmation(confirmation_id) == ("test", {"value": "x"})
    assert claim_confirmation(confirmation_id) is None
    assert resolve_confirmation(confirmation_id, False) is False


def test_scheduler_returns_due_task_once(tmp_path, monkeypatch):
    database_path = str(tmp_path / "scheduler.db")
    monkeypatch.setattr(config, "DB_PATH", database_path)
    monkeypatch.setattr(db, "DB_PATH", database_path)
    db.init_db()

    schedule_task("test", "system_info", 60)

    assert len(list_due_tasks()) == 1
    assert list_due_tasks() == []


def test_scheduler_deduplicates_identical_enabled_tasks(tmp_path, monkeypatch):
    database_path = str(tmp_path / "duplicate-scheduler.db")
    monkeypatch.setattr(config, "DB_PATH", database_path)
    monkeypatch.setattr(db, "DB_PATH", database_path)
    db.init_db()

    original_id = schedule_task("system check", "system_info", 60, {"detail": "basic"})
    duplicate_id = schedule_task(
        "system check",
        "system_info",
        60,
        {"detail": "basic"},
    )
    different_id = schedule_task("system check", "system_info", 60, {"detail": "full"})

    assert duplicate_id == original_id
    assert different_id != original_id
    assert len(list_due_tasks()) == 2


def test_scheduler_coalesces_preexisting_duplicate_tasks(tmp_path, monkeypatch):
    database_path = str(tmp_path / "legacy-duplicates.db")
    monkeypatch.setattr(config, "DB_PATH", database_path)
    monkeypatch.setattr(db, "DB_PATH", database_path)
    db.init_db()

    original_id = schedule_task("system check", "system_info", 60, {"detail": "basic"})
    with db.get_connection() as connection:
        original = connection.execute(
            "SELECT interval_sec, next_run_at FROM scheduled_tasks WHERE task_id = ?",
            (original_id,),
        ).fetchone()
        connection.execute(
            "INSERT INTO scheduled_tasks "
            "(task_id, name, operation, request_json, interval_sec, next_run_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                "legacy-duplicate",
                "system check",
                "system_info",
                '{"detail":"basic"}',
                original["interval_sec"],
                original["next_run_at"],
            ),
        )

    due_tasks = list_due_tasks()

    assert len(due_tasks) == 1
    assert due_tasks[0]["task_id"] == original_id
    with db.get_connection() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM scheduled_tasks WHERE enabled = 1"
        ).fetchone()[0] == 2
    assert list_due_tasks() == []


def test_scheduler_coalesces_duplicates_with_different_next_run_times(tmp_path, monkeypatch):
    database_path = str(tmp_path / "staggered-duplicates.db")
    monkeypatch.setattr(config, "DB_PATH", database_path)
    monkeypatch.setattr(db, "DB_PATH", database_path)
    db.init_db()

    original_id = schedule_task("system check", "system_info", 60, {"detail": "basic"})
    duplicate_id = "legacy-staggered-duplicate"
    with db.get_connection() as connection:
        connection.execute(
            "INSERT INTO scheduled_tasks "
            "(task_id, name, operation, request_json, interval_sec, next_run_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                duplicate_id,
                "system check",
                "system_info",
                '{"detail":"basic"}',
                60,
                "2999-01-01T00:00:00+00:00",
            ),
        )
        connection.execute(
            "UPDATE scheduled_tasks SET next_run_at = ? WHERE task_id = ?",
            ("2000-01-01T00:00:00+00:00", original_id),
        )

    assert [task["task_id"] for task in list_due_tasks()] == [original_id]
    with db.get_connection() as connection:
        next_runs = connection.execute(
            "SELECT next_run_at FROM scheduled_tasks WHERE task_id IN (?, ?)",
            (original_id, duplicate_id),
        ).fetchall()
    assert len({row["next_run_at"] for row in next_runs}) == 1
    assert list_due_tasks() == []


def test_scheduler_cannot_resume_task_when_identical_task_is_active(tmp_path, monkeypatch):
    database_path = str(tmp_path / "resume-duplicate.db")
    monkeypatch.setattr(config, "DB_PATH", database_path)
    monkeypatch.setattr(db, "DB_PATH", database_path)
    db.init_db()

    original_id = schedule_task("system check", "system_info", 60)
    paused_id = schedule_task("paused check", "system_info", 60)
    with db.get_connection() as connection:
        connection.execute(
            "UPDATE scheduled_tasks SET name = ? WHERE task_id = ?",
            ("system check", paused_id),
        )
    assert set_task_enabled(paused_id, False)

    with pytest.raises(ValueError, match="同じ内容"):
        set_task_enabled(paused_id, True)

    assert [task["task_id"] for task in list_due_tasks()] == [original_id]


def test_scheduler_allows_recreating_a_disabled_task(tmp_path, monkeypatch):
    database_path = str(tmp_path / "disabled-scheduler.db")
    monkeypatch.setattr(config, "DB_PATH", database_path)
    monkeypatch.setattr(db, "DB_PATH", database_path)
    db.init_db()

    original_id = schedule_task("system check", "system_info", 60)
    assert set_task_enabled(original_id, False)

    replacement_id = schedule_task("system check", "system_info", 60)

    assert replacement_id != original_id
    assert len(list_due_tasks()) == 1


def test_scheduler_coalesces_missed_intervals(tmp_path, monkeypatch):
    database_path = str(tmp_path / "missed-scheduler.db")
    monkeypatch.setattr(config, "DB_PATH", database_path)
    monkeypatch.setattr(db, "DB_PATH", database_path)
    db.init_db()

    task_id = schedule_task("system check", "system_info", 60)
    with db.get_connection() as connection:
        connection.execute(
            "UPDATE scheduled_tasks SET next_run_at = ? WHERE task_id = ?",
            ("2000-01-01T00:00:00+00:00", task_id),
        )

    due_tasks = list_due_tasks()
    assert [task["task_id"] for task in due_tasks] == [task_id]
    with db.get_connection() as connection:
        row = connection.execute(
            "SELECT next_run_at FROM scheduled_tasks WHERE task_id = ?",
            (task_id,),
        ).fetchone()
    assert row is not None
    assert row["next_run_at"] > "2000-01-01T00:00:00+00:00"
    assert list_due_tasks() == []


def test_confirmation_can_be_cancelled_before_execution(tmp_path, monkeypatch):
    database_path = str(tmp_path / "cancel.db")
    monkeypatch.setattr(config, "DB_PATH", database_path)
    monkeypatch.setattr(db, "DB_PATH", database_path)
    db.init_db()

    confirmation_id = create_confirmation("system_info", {})
    assert cancel_confirmation(confirmation_id) is True
    assert claim_confirmation(confirmation_id) is None
    assert cancel_confirmation(confirmation_id) is False
