"""Long-term chat memory must be explicitly requested."""

import memory_store


def test_register_chat_memory_skips_without_explicit_request():
    class UnexpectedAccess:
        def __getattr__(self, _name):
            raise AssertionError("memory dependencies must not be used")

    assert memory_store.register_chat_memory(
        "question",
        "answer",
        UnexpectedAccess(),
        UnexpectedAccess(),
        auto_tag="test",
    ) is False


def test_register_chat_memory_stores_when_explicitly_requested(monkeypatch):
    class Collection:
        def __init__(self):
            self.upserts = []

        def get(self, **_kwargs):
            return {"ids": []}

        def upsert(self, **kwargs):
            self.upserts.append(kwargs)

    collection = Collection()
    monkeypatch.setattr(memory_store, "embed_passage", lambda _model, text: [text])

    assert memory_store.register_chat_memory(
        "question",
        "answer",
        object(),
        collection,
        auto_tag="test",
        user_requested=True,
    ) is True
    assert len(collection.upserts) == 1
    assert len(collection.upserts[0]["ids"]) == 2


def test_prune_chat_memory_keeps_newest_groups():
    class Collection:
        def __init__(self):
            self.records = [
                ("old-q", {"parent_text": "old", "created_at": "2020-01-01T00:00:00+00:00"}),
                ("old-a", {"parent_text": "old", "created_at": "2020-01-01T00:00:00+00:00"}),
                ("new-q", {"parent_text": "new", "created_at": "2026-01-01T00:00:00+00:00"}),
                ("new-a", {"parent_text": "new", "created_at": "2026-01-01T00:00:00+00:00"}),
            ]
            self.deleted = []

        def get(self, limit, offset, include):
            page = self.records[offset:offset + limit]
            return {
                "ids": [record[0] for record in page],
                "metadatas": [record[1] for record in page],
            }

        def delete(self, where):
            values = where["parent_text"]["$in"]
            self.deleted.extend(values)

    collection = Collection()

    assert memory_store.prune_chat_memory(collection, 1, page_size=1) == 1
    assert collection.deleted == ["old"]
