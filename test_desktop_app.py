import sys
from types import SimpleNamespace

import desktop_app
import pytest


class _FakeProcess:
    def __init__(self):
        self.running = True
        self.terminated = False

    def poll(self):
        return None if self.running else 0

    def terminate(self):
        self.terminated = True
        self.running = False

    def wait(self, timeout=None):
        return 0


def test_desktop_window_uses_loopback_and_stops_streamlit(monkeypatch):
    process = _FakeProcess()
    captured = {}
    fake_webview = SimpleNamespace(
        create_window=lambda title, url, **kwargs: captured.update(
            {"title": title, "url": url, "kwargs": kwargs}
        ),
        start=lambda **kwargs: captured.update({"webview_start": kwargs}),
    )
    monkeypatch.setitem(sys.modules, "webview", fake_webview)
    monkeypatch.setattr(desktop_app, "_find_free_port", lambda: 8543)
    monkeypatch.setattr(desktop_app, "_start_streamlit", lambda _port: process)
    monkeypatch.setattr(desktop_app, "_wait_for_streamlit", lambda *_args: None)

    desktop_app.run_desktop()

    assert captured["title"] == "Jarvis"
    assert captured["url"] == "http://127.0.0.1:8543/"
    assert captured["webview_start"] == {"gui": "edgechromium"}
    assert process.terminated


def test_desktop_window_stops_streamlit_when_server_fails(monkeypatch):
    process = _FakeProcess()
    fake_webview = SimpleNamespace(
        create_window=lambda *_args, **_kwargs: None,
        start=lambda **_kwargs: None,
    )
    monkeypatch.setitem(sys.modules, "webview", fake_webview)
    monkeypatch.setattr(desktop_app, "_find_free_port", lambda: 8543)
    monkeypatch.setattr(desktop_app, "_start_streamlit", lambda _port: process)
    monkeypatch.setattr(
        desktop_app,
        "_wait_for_streamlit",
        lambda *_args: (_ for _ in ()).throw(TimeoutError("UI startup timeout")),
    )

    with pytest.raises(TimeoutError, match="UI startup timeout"):
        desktop_app.run_desktop()

    assert process.terminated


def test_streamlit_server_is_headless_and_bound_to_loopback(tmp_path, monkeypatch):
    captured = {}
    monkeypatch.setattr(desktop_app, "DESKTOP_LOG", tmp_path / "desktop.log")

    def fake_popen(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        return object()

    monkeypatch.setattr(desktop_app.subprocess, "Popen", fake_popen)

    desktop_app._start_streamlit(8765)

    assert "--server.address=127.0.0.1" in captured["command"]
    assert "--server.port=8765" in captured["command"]
    assert "--server.headless=true" in captured["command"]
    assert captured["kwargs"]["stderr"] == desktop_app.subprocess.STDOUT
