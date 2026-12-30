"""Jarvis Coreの単一起動ロックのテスト。"""

import logging
import socket
import sys
import threading
import pytest
from types import SimpleNamespace

import jarvis_core


def test_wait_for_api_server_returns_after_health_check(monkeypatch):
    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

    monkeypatch.setattr(jarvis_core.urllib.request, "urlopen", lambda *args, **kwargs: Response())
    thread = jarvis_core.threading.Thread()
    monkeypatch.setattr(thread, "is_alive", lambda: True)

    jarvis_core._wait_for_api_server(thread, [])


def test_wait_for_api_server_raises_original_error():
    original_error = OSError("port is already in use")

    with pytest.raises(RuntimeError) as error:
        jarvis_core._wait_for_api_server(jarvis_core.threading.Thread(), [original_error])

    assert error.value.__cause__ is original_error


def test_core_detects_api_thread_failure():
    original_error = OSError("port is already in use")

    with pytest.raises(RuntimeError) as error:
        jarvis_core._ensure_api_thread_running(
            jarvis_core.threading.Thread(),
            [original_error],
        )

    assert error.value.__cause__ is original_error


def test_core_detects_api_thread_stopping_unexpectedly():
    thread = jarvis_core.threading.Thread()

    with pytest.raises(RuntimeError, match="予期せず終了"):
        jarvis_core._ensure_api_thread_running(thread, [])


def test_run_forever_releases_lock_if_database_initialization_fails(monkeypatch):
    released = []
    monkeypatch.setattr(jarvis_core, "validate_environment", lambda: None)
    monkeypatch.setattr(jarvis_core, "_acquire_single_instance_lock", lambda: None)
    monkeypatch.setattr(jarvis_core, "_register_signal_handlers", lambda: None)
    monkeypatch.setattr(
        jarvis_core,
        "init_db",
        lambda: (_ for _ in ()).throw(RuntimeError("database unavailable")),
    )
    monkeypatch.setattr(jarvis_core, "_release_single_instance_lock", lambda: released.append(True))

    with pytest.raises(RuntimeError, match="database unavailable"):
        jarvis_core.run_forever()

    assert released == [True]


def test_api_server_uses_uvicorn_server_object_for_graceful_stop(monkeypatch):
    class FakeServer:
        def __init__(self, _config):
            self.ran = False

        def run(self):
            self.ran = True

    fake_uvicorn = SimpleNamespace(
        Config=lambda *_args, **_kwargs: object(),
        Server=FakeServer,
    )
    fake_api = SimpleNamespace(app=object())
    monkeypatch.setitem(sys.modules, "uvicorn", fake_uvicorn)
    monkeypatch.setitem(sys.modules, "core_api", fake_api)
    servers = []
    errors = []

    jarvis_core._start_api_server(servers, errors)

    assert servers and servers[0].ran
    assert errors == []


def test_real_api_server_starts_and_stops_cleanly(monkeypatch):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    monkeypatch.setattr(jarvis_core, "CORE_API_HOST", "127.0.0.1")
    monkeypatch.setattr(jarvis_core, "CORE_API_PORT", port)
    monkeypatch.setattr(jarvis_core, "CORE_API_BASE_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setattr(jarvis_core, "logger", logging.getLogger("test_core_api_lifecycle"))
    servers = []
    errors = []
    thread = threading.Thread(target=jarvis_core._start_api_server, args=(servers, errors), daemon=True)
    thread.start()

    try:
        jarvis_core._wait_for_api_server(thread, errors)
    finally:
        if servers:
            servers[0].should_exit = True
        thread.join(timeout=10)

    assert not thread.is_alive()
    assert errors == []


def test_shutdown_signal_sets_event():
    jarvis_core._shutdown_event.clear()

    jarvis_core._handle_shutdown_signal(2, None)

    assert jarvis_core._shutdown_event.is_set()
    jarvis_core._shutdown_event.clear()


def test_acquire_single_instance_replaces_stale_pid_file(tmp_path, monkeypatch):
    pid_file = tmp_path / "jarvis_core.pid"
    pid_file.write_text("999999", encoding="utf-8")
    monkeypatch.setattr(jarvis_core, "CORE_PID_FILE", str(pid_file))
    monkeypatch.setattr(jarvis_core, "_pid_is_running", lambda pid: False)

    jarvis_core._acquire_single_instance_lock()

    assert pid_file.read_text(encoding="utf-8") == str(jarvis_core.os.getpid())
    jarvis_core._release_single_instance_lock()
    assert not pid_file.exists()


def test_acquire_single_instance_rejects_running_pid(tmp_path, monkeypatch):
    pid_file = tmp_path / "jarvis_core.pid"
    pid_file.write_text("1234", encoding="utf-8")
    monkeypatch.setattr(jarvis_core, "CORE_PID_FILE", str(pid_file))
    monkeypatch.setattr(jarvis_core, "_pid_is_running", lambda pid: True)

    with pytest.raises(SystemExit):
        jarvis_core._acquire_single_instance_lock()

    assert pid_file.read_text(encoding="utf-8") == "1234"
