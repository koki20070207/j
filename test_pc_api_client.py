import json
import urllib.error

import pytest

import pc_api_client


class _Response:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def read(self, limit):
        return self.body[:limit]

    def close(self):
        pass


def test_request_core_api_adds_token_and_encodes_request(monkeypatch):
    captured = {}
    response = _Response(json.dumps({"files": ["my file.pdf"]}).encode("utf-8"))
    monkeypatch.setattr(pc_api_client, "get_core_api_token", lambda: "local-token")
    monkeypatch.setattr(pc_api_client, "CORE_API_BASE_URL", "http://127.0.0.1:8765")

    def fake_urlopen(request, timeout):
        captured["request"] = request
        captured["timeout"] = timeout
        return response

    monkeypatch.setattr(pc_api_client.urllib.request, "urlopen", fake_urlopen)

    result = pc_api_client.request_core_api(
        "POST",
        "/pc/search",
        params={"pattern": "*.pdf"},
        payload={"root": "C:\\Users\\Kouki\\My Files"},
    )

    assert result == {"files": ["my file.pdf"]}
    assert captured["request"].get_header("X-jarvis-token") == "local-token"
    assert captured["request"].get_method() == "POST"
    assert "pattern=%2A.pdf" in captured["request"].full_url
    assert captured["timeout"] >= 30
    assert json.loads(captured["request"].data) == {
        "root": "C:\\Users\\Kouki\\My Files",
    }


def test_request_core_api_rejects_non_relative_endpoint(monkeypatch):
    monkeypatch.setattr(pc_api_client, "get_core_api_token", lambda: "local-token")

    with pytest.raises(ValueError, match="relative path"):
        pc_api_client.request_core_api("GET", "http://example.com/pc/files")


def test_request_core_api_reports_connection_failure(monkeypatch):
    monkeypatch.setattr(pc_api_client, "get_core_api_token", lambda: "local-token")
    monkeypatch.setattr(
        pc_api_client.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            urllib.error.URLError("connection refused")
        ),
    )

    with pytest.raises(pc_api_client.CoreApiClientError, match="Coreに接続できません"):
        pc_api_client.request_core_api("GET", "/pc/system")


def test_request_core_api_reports_http_error_detail(monkeypatch):
    monkeypatch.setattr(pc_api_client, "get_core_api_token", lambda: "local-token")

    def raise_http_error(*_args, **_kwargs):
        raise urllib.error.HTTPError(
            "http://127.0.0.1/pc/files",
            401,
            "Unauthorized",
            {},
            _Response(b'{"detail":"invalid token"}'),
        )

    monkeypatch.setattr(pc_api_client.urllib.request, "urlopen", raise_http_error)

    with pytest.raises(pc_api_client.CoreApiClientError, match="401.*invalid token"):
        pc_api_client.request_core_api("GET", "/pc/files")
