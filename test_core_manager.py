import json
from types import SimpleNamespace

import core_manager
import pytest


class _Response:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def read(self):
        return self.body


class _RunningProcess:
    pid = 1234

    def poll(self):
        return None


def test_check_core_status_returns_valid_health(monkeypatch):
    body = json.dumps({"status": "ok", "uptime_sec": 4.0}).encode("utf-8")
    monkeypatch.setattr(
        core_manager.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: _Response(body),
    )

    assert core_manager.check_core_status() == {
        "status": "ok",
        "uptime_sec": 4.0,
    }


def test_start_core_does_not_spawn_when_already_healthy(monkeypatch):
    monkeypatch.setattr(core_manager, "check_core_status", lambda: {"status": "ok"})
    monkeypatch.setattr(
        core_manager.subprocess,
        "Popen",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("unexpected spawn")),
    )

    assert core_manager.start_core_process() is None


def test_start_core_spawns_hidden_process_and_redirects_diagnostics(tmp_path, monkeypatch):
    core_script = tmp_path / "jarvis_core.py"
    core_script.write_text("", encoding="utf-8")
    log_path = tmp_path / "jarvis_core.log.launcher.log"
    captured = {}
    process = _RunningProcess()

    monkeypatch.setattr(core_manager, "check_core_status", lambda: None)
    monkeypatch.setattr(core_manager, "CORE_SCRIPT_PATH", core_script)
    monkeypatch.setattr(core_manager, "CORE_LAUNCHER_LOG", log_path)

    def fake_popen(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        return process

    monkeypatch.setattr(core_manager.subprocess, "Popen", fake_popen)

    assert core_manager.start_core_process() is process
    assert captured["command"][-1] == str(core_script)
    assert captured["kwargs"]["stdout"].name == str(log_path)
    assert captured["kwargs"]["stderr"] == core_manager.subprocess.STDOUT
    assert log_path.exists()


def test_start_core_reports_immediate_process_exit(tmp_path, monkeypatch):
    core_script = tmp_path / "jarvis_core.py"
    core_script.write_text("", encoding="utf-8")
    monkeypatch.setattr(core_manager, "check_core_status", lambda: None)
    monkeypatch.setattr(core_manager, "CORE_SCRIPT_PATH", core_script)
    monkeypatch.setattr(
        core_manager,
        "CORE_LAUNCHER_LOG",
        tmp_path / "jarvis_core.log.launcher.log",
    )
    monkeypatch.setattr(core_manager.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(
        core_manager.subprocess,
        "Popen",
        lambda *_args, **_kwargs: SimpleNamespace(poll=lambda: 1),
    )

    with pytest.raises(RuntimeError, match="起動直後に終了"):
        core_manager.start_core_process()
