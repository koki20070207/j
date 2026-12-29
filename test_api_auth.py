"""Core API authentication boundary tests."""

from fastapi.testclient import TestClient

import api_auth
import config
import db
from core_api import app


def test_health_is_public_but_other_endpoints_require_local_token(tmp_path, monkeypatch):
    monkeypatch.setattr(api_auth, "CORE_API_TOKEN_FILE", str(tmp_path / "api-token"))
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "api.db"))
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "api.db"))
    db.init_db()
    client = TestClient(app)

    assert client.get("/health").status_code == 200
    assert client.get("/operations").status_code == 401

    token = api_auth.get_core_api_token()
    response = client.get("/operations", headers={"X-Jarvis-Token": token})

    assert response.status_code == 200
