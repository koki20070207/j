"""Incremental, conflict-safe chat session persistence tests."""

import config
import db
from memory_store import delete_chat_session, load_chat_sessions, save_chat_sessions


def _use_database(tmp_path, monkeypatch, name):
    database_path = str(tmp_path / name)
    monkeypatch.setattr(config, "DB_PATH", database_path)
    monkeypatch.setattr(db, "DB_PATH", database_path)
    db.init_db()


def test_saving_one_session_preserves_unrelated_sessions(tmp_path, monkeypatch):
    _use_database(tmp_path, monkeypatch, "sessions.db")
    assert save_chat_sessions({"first": {"title": "First", "messages": [
        {"role": "user", "content": "question"},
    ]}})
    assert save_chat_sessions({"second": {"title": "Second", "messages": [
        {"role": "user", "content": "other question"},
    ]}})

    sessions = load_chat_sessions()

    assert set(sessions) == {"first", "second"}


def test_stale_session_snapshot_cannot_overwrite_newer_messages(tmp_path, monkeypatch):
    _use_database(tmp_path, monkeypatch, "stale-snapshot.db")
    stale = {"thread": {"title": "Thread", "messages": [
        {"role": "user", "content": "first"},
    ]}}
    assert save_chat_sessions(stale)
    current = {"thread": {"title": "Thread", "messages": [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "new response"},
    ]}}
    assert save_chat_sessions(current)

    assert save_chat_sessions(stale) is False
    assert load_chat_sessions()["thread"]["messages"] == current["thread"]["messages"]


def test_stale_snapshot_rejection_does_not_partially_save_other_sessions(tmp_path, monkeypatch):
    _use_database(tmp_path, monkeypatch, "atomic-snapshot-rejection.db")
    assert save_chat_sessions({
        "existing": {"title": "Original title", "messages": [
            {"role": "user", "content": "first"},
        ]},
    })
    stale = {
        "new-session": {"title": "Should not be saved", "messages": []},
        "existing": {"title": "Stale title", "messages": []},
    }

    assert save_chat_sessions(stale) is False
    sessions = load_chat_sessions()

    assert set(sessions) == {"existing"}
    assert sessions["existing"]["title"] == "Original title"


def test_delete_chat_session_only_removes_requested_thread(tmp_path, monkeypatch):
    _use_database(tmp_path, monkeypatch, "delete-session.db")
    assert save_chat_sessions({
        "first": {"title": "First", "messages": []},
        "second": {"title": "Second", "messages": []},
    })

    assert delete_chat_session("first")
    assert not delete_chat_session("first")
    assert set(load_chat_sessions()) == {"second"}
