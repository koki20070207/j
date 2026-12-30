import json
import urllib.error

import register_startup


class _Response:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def read(self, _limit):
        return self.body


def test_core_health_status_reports_running_api(monkeypatch, capsys):
    body = json.dumps({"status": "ok", "uptime_sec": 12.5}).encode("utf-8")
    monkeypatch.setattr(
        register_startup.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: _Response(body),
    )

    register_startup._print_core_api_status()

    assert "Core API: 稼働中（uptime=12.5秒）" in capsys.readouterr().out


def test_core_health_status_reports_unavailable_api(monkeypatch, capsys):
    monkeypatch.setattr(
        register_startup.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            urllib.error.URLError("connection refused")
        ),
    )

    register_startup._print_core_api_status()

    assert "Core API: 応答なし" in capsys.readouterr().out
