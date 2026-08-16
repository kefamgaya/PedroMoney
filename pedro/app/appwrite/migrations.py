import asyncio
import inspect
import time
import warnings
from datetime import datetime, timezone
from typing import Any

from appwrite.services.databases import Databases

import pedro.app.appwrite.compat  # noqa: F401  — applies SDK parse-response patch

warnings.filterwarnings(
    "ignore",
    message=r"Call to deprecated function 'list_(collections|attributes|indexes)'.*",
    category=DeprecationWarning,
)

from pedro.app.appwrite.schemas import (
    Attribute,
    CollectionSchema,
    SCHEMAS,
)
from pedro.app.config import get_settings
from pedro.app.logging_config import configure_logging, get_logger

log = get_logger("pedro.migrations")


async def _call(method, *args: Any, **kwargs: Any) -> Any:
    """Call a Databases method, awaiting if it returns a coroutine.

    The Appwrite Python SDK has gone back and forth between sync and async
    APIs across versions. Older builds (4.x) returned dicts; newer builds
    (15+) return typed Pydantic models. Some methods on 1.7.4 servers
    return sync objects. This helper makes the caller agnostic.
    """
    result = method(*args, **kwargs)
    if inspect.isawaitable(result):
        result = await result
    return result


async def _call_write(method, *args: Any, **kwargs: Any) -> bool:
    """Call a write method, treating strict-parse errors on the response as success.

    The newer SDK (1.9.5+) wraps responses in Pydantic models with
    required fields like `bytesMax`/`bytesUsed` that 1.7.4 servers don't
    return. For write operations we don't care about the response shape —
    we just want the server to have accepted the call. So if the SDK
    raises an "Unable to parse response" error, we log it and return True.
    """
    try:
        await _call(method, *args, **kwargs)
        return True
    except Exception as exc:
        if "Unable to parse response" in str(exc) or "validation errors" in str(exc):
            log.info(
                "legacy_server_response_parse_skipped",
                method=getattr(method, "__name__", "?"),
                error=str(exc)[:200],
            )
            return True
        raise


def _extract(result: Any, *keys: str) -> list[Any]:
    """Pull a list out of either a dict (older SDKs) or an object (newer SDKs).

    Tries each key in order on dicts; on objects, tries each key as an
    attribute. Returns the first non-empty list, else [].
    """
    if result is None:
        return []
    if isinstance(result, dict):
        for k in keys:
            v = result.get(k)
            if v:
                return list(v)
        return []
    for k in keys:
        v = getattr(result, k, None)
        if v:
            return list(v)
    return []


async def ensure_database(databases: Databases) -> None:
    settings = get_settings()
    db_id = settings.appwrite_database_id
    try:
        await _call(databases.get, database_id=db_id)
        log.info("database_exists", database_id=db_id)
        return
    except Exception:
        pass
    try:
        await _call(databases.create, database_id=db_id, name=db_id)
        log.info("database_created", database_id=db_id)
    except Exception as exc:
        msg = str(exc).lower()
        if "already exists" in msg or "duplicate" in msg:
            log.info("database_exists", database_id=db_id)
            return
        raise


async def list_collection_ids(databases: Databases, database_id: str) -> set[str]:
    result = await _call(databases.list_collections, database_id=database_id)
    return {_collection_id(c) for c in _extract(result, "collections", "items")}


async def list_attribute_keys(
    databases: Databases, database_id: str, collection_id: str
) -> set[str]:
    try:
        result = await _call(
            databases.list_attributes,
            database_id=database_id,
            collection_id=collection_id,
        )
    except Exception:
        return set()
    return {_attr_key(a) for a in _extract(result, "attributes", "items")}


async def list_index_keys(
    databases: Databases, database_id: str, collection_id: str
) -> set[str]:
    try:
        result = await _call(
            databases.list_indexes,
            database_id=database_id,
            collection_id=collection_id,
        )
    except Exception:
        return set()
    return {_index_key(i) for i in _extract(result, "indexes", "items")}


async def ensure_collection(
    databases: Databases, database_id: str, schema: CollectionSchema
) -> None:
    existing = await list_collection_ids(databases, database_id)
    if schema.id in existing:
        log.info("collection_exists", collection_id=schema.id)
    else:
        await _call_write(
            databases.create_collection,
            database_id=database_id,
            collection_id=schema.id,
            name=schema.name,
            permissions=[],
            document_security=False,
        )
        log.info("collection_created", collection_id=schema.id)

    await ensure_attributes(databases, database_id, schema)
    await wait_attributes_available(databases, database_id, schema)
    await ensure_indexes(databases, database_id, schema)


async def wait_attributes_available(
    databases: Databases,
    database_id: str,
    schema: CollectionSchema,
    timeout: float = 90.0,
    interval: float = 0.5,
) -> None:
    """Wait until every schema attribute reports an ``available`` status.

    Appwrite creates attributes asynchronously in a background worker.
    Creating an index (or writing documents) against an attribute that is
    still ``processing`` fails with ``attribute_not_available``. Poll
    ``list_attributes`` until all attributes settle, then let the caller
    proceed.
    """
    keys = {a.key for a in schema.attributes}
    if not keys:
        return
    deadline = time.monotonic() + timeout
    while True:
        result = await _call(
            databases.list_attributes,
            database_id=database_id,
            collection_id=schema.id,
        )
        attrs = _extract(result, "attributes", "items")
        statuses = {_attr_key(a): _attr_status(a) for a in attrs}
        failed = {k for k in keys if statuses.get(k) == "failed"}
        if failed:
            raise RuntimeError(
                f"Attribute creation failed for: {sorted(failed)}"
            )
        pending = {k for k in keys if statuses.get(k) != "available"}
        if not pending:
            return
        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"Attributes not available after {timeout}s: {sorted(pending)}"
            )
        await asyncio.sleep(interval)


async def ensure_attributes(
    databases: Databases, database_id: str, schema: CollectionSchema
) -> None:
    existing = await list_attribute_keys(databases, database_id, schema.id)
    for attr in schema.attributes:
        if attr.key in existing:
            continue
        await _create_attribute(databases, database_id, schema.id, attr)
        log.info("attribute_created", collection_id=schema.id, key=attr.key)


async def _create_attribute(
    databases: Databases, database_id: str, collection_id: str, attr: Attribute
) -> None:
    if attr.type == "string":
        await _call_write(
            databases.create_string_attribute,
            database_id=database_id,
            collection_id=collection_id,
            key=attr.key,
            size=attr.size or 64,
            required=attr.required,
            default=attr.default,
            array=attr.array,
        )
    elif attr.type == "integer":
        await _call_write(
            databases.create_integer_attribute,
            database_id=database_id,
            collection_id=collection_id,
            key=attr.key,
            required=attr.required,
            default=attr.default,
            array=attr.array,
        )
    elif attr.type == "float":
        await _call_write(
            databases.create_float_attribute,
            database_id=database_id,
            collection_id=collection_id,
            key=attr.key,
            required=attr.required,
            default=attr.default,
            array=attr.array,
        )
    elif attr.type == "boolean":
        await _call_write(
            databases.create_boolean_attribute,
            database_id=database_id,
            collection_id=collection_id,
            key=attr.key,
            required=attr.required,
            default=attr.default,
            array=attr.array,
        )
    elif attr.type == "datetime":
        await _call_write(
            databases.create_datetime_attribute,
            database_id=database_id,
            collection_id=collection_id,
            key=attr.key,
            required=attr.required,
            default=attr.default,
            array=attr.array,
        )


async def ensure_indexes(
    databases: Databases, database_id: str, schema: CollectionSchema
) -> None:
    existing = await list_index_keys(databases, database_id, schema.id)
    for idx in schema.indexes:
        if idx.key in existing:
            continue
        await _call_write(
            databases.create_index,
            database_id=database_id,
            collection_id=schema.id,
            key=idx.key,
            type=idx.type,
            attributes=idx.attributes,
            orders=idx.orders,
        )
        log.info("index_created", collection_id=schema.id, index=idx.key)


async def run_migrations(databases: Databases | None = None) -> None:
    if databases is None:
        from pedro.app.appwrite.client import get_databases

        databases = get_databases()

    settings = get_settings()
    database_id = settings.appwrite_database_id

    await ensure_database(databases)
    for schema in SCHEMAS:
        await ensure_collection(databases, database_id, schema)

    log.info("migrations_done", database_id=database_id, ts=datetime.now(timezone.utc).isoformat())


def _get_id(c: Any, *keys: str) -> str:
    if isinstance(c, dict):
        for k in keys:
            v = c.get(k)
            if v:
                return str(v)
        return ""
    for k in keys:
        v = getattr(c, k, None)
        if v:
            return str(v)
    return ""


def _collection_id(c: Any) -> str:
    return _get_id(c, "$id", "id", "name")


def _attr_key(a: Any) -> str:
    return _get_id(a, "key", "$id")


def _attr_status(a: Any) -> str:
    if isinstance(a, dict):
        return str(a.get("status", "") or "")
    return str(getattr(a, "status", "") or "")


def _index_key(i: Any) -> str:
    return _get_id(i, "key", "$id")


if __name__ == "__main__":
    configure_logging()
    asyncio.run(run_migrations())
