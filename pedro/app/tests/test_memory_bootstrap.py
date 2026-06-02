"""Tests for Qdrant collection bootstrap."""

from __future__ import annotations

import os

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

from types import SimpleNamespace

from pedro.app.agent.memory_bootstrap import ensure_collection


class _StubQdrant:
    def __init__(self) -> None:
        self.existing: set[str] = set()
        self.created: list[dict] = []
        self.indexes: list[dict] = []

    def get_collections(self):
        return SimpleNamespace(
            collections=[SimpleNamespace(name=n) for n in self.existing]
        )

    def create_collection(self, *, collection_name, vectors_config):
        self.existing.add(collection_name)
        self.created.append(
            {"name": collection_name, "size": vectors_config.size, "dist": str(vectors_config.distance)}
        )

    def create_payload_index(self, *, collection_name, field_name, field_schema):
        self.indexes.append(
            {"name": collection_name, "field": field_name, "schema": str(field_schema)}
        )


def test_ensure_collection_creates_with_cosine_when_missing() -> None:
    client = _StubQdrant()
    created = ensure_collection(client, collection_name="memories", dim=1536)
    assert created is True
    assert len(client.created) == 1
    assert client.created[0]["name"] == "memories"
    assert client.created[0]["size"] == 1536
    field_names = {ix["field"] for ix in client.indexes}
    assert field_names == {
        "kind",
        "content_hash",
        "created_at",
        "role",
        "chat_id",
        "intent",
        "expires_at",
    }


def test_ensure_collection_is_idempotent() -> None:
    client = _StubQdrant()
    ensure_collection(client, collection_name="memories", dim=1536)
    created_count_after_first = len(client.created)
    index_count_after_first = len(client.indexes)
    created = ensure_collection(client, collection_name="memories", dim=1536)
    assert created is False
    assert len(client.created) == created_count_after_first
    assert len(client.indexes) == index_count_after_first
