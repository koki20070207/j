"""Keep automated tests isolated from the developer's local application database."""

import pytest

import config
import db


@pytest.fixture(autouse=True)
def isolate_default_database(tmp_path_factory, monkeypatch):
    database_path = str(tmp_path_factory.mktemp("jarvis-db") / "test-jarvis.db")
    monkeypatch.setattr(config, "DB_PATH", database_path)
    monkeypatch.setattr(db, "DB_PATH", database_path)
    db.init_db()
