"""Qdrant collection bootstrap.

Idempotent helper to ensure the memory collection exists with the right
vector config and payload indexes. Safe to call on every app startup.
"""

from __future__ import annotations

from typing import Any

from pedro.app.logging_config import get_logger

log = get_logger("pedro.memory_bootstrap")


def ensure_collection(
    qdrant_client,
    *,
    collection_name: str,
    dim: int,
) -> bool:
    """Create the collection if missing. Returns True if created, False if it already existed."""
    from qdrant_client.http.exceptions import UnexpectedResponse

    existing = {c.name for c in qdrant_client.get_collections().collections}
    if collection_name in existing:
        log.info("qdrant.collection.exists", name=collection_name)
        return False

    from qdrant_client.models import Distance, VectorParams

    try:
        qdrant_client.create_collection(
            collection_name=collection_name,
            vectors_config=VectorParams(size=dim, distance=Distance.COSINE),
        )
        log.info("qdrant.collection.created", name=collection_name, dim=dim)
    except UnexpectedResponse as exc:
        log.warning("qdrant.collection.create_failed", name=collection_name, error=str(exc))
        return False

    _ensure_payload_indexes(qdrant_client, collection_name=collection_name)
    return True


def _ensure_payload_indexes(qdrant_client, *, collection_name: str) -> None:
    from qdrant_client.models import PayloadSchemaType

    indexes: list[dict[str, Any]] = [
        {"field_name": "kind", "field_schema": PayloadSchemaType.KEYWORD},
        {"field_name": "content_hash", "field_schema": PayloadSchemaType.KEYWORD},
        {"field_name": "created_at", "field_schema": PayloadSchemaType.DATETIME},
        {"field_name": "role", "field_schema": PayloadSchemaType.KEYWORD},
        {"field_name": "chat_id", "field_schema": PayloadSchemaType.KEYWORD},
        {"field_name": "intent", "field_schema": PayloadSchemaType.KEYWORD},
        {"field_name": "expires_at", "field_schema": PayloadSchemaType.DATETIME},
    ]
    for ix in indexes:
        try:
            qdrant_client.create_payload_index(
                collection_name=collection_name,
                field_name=ix["field_name"],
                field_schema=ix["field_schema"],
            )
        except Exception as exc:
            log.warning(
                "qdrant.index.create_failed",
                name=collection_name,
                field=ix["field_name"],
                error=str(exc),
            )
