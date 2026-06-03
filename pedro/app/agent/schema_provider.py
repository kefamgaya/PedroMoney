"""Schema introspection for the LLM-driven tool router.

Pedro's LLM needs to know what data the user actually has stored so it
can answer questions like "do I have any salary recurring payment?" and
"what categories exist?". This module renders the Appwrite collection
schema + live data stats into a short, LLM-friendly text block.
"""

from __future__ import annotations

from typing import Any

from pedro.app.appwrite.ids import ALL_COLLECTIONS
from pedro.app.appwrite.schemas import SCHEMAS
from pedro.app.logging_config import get_logger

log = get_logger("pedro.schema_provider")


def _format_collection(schema) -> str:
    lines = [f"- {schema.id}: {schema.name}"]
    if schema.attributes:
        attrs = ", ".join(
            f"{a.key}({a.type}{', required' if a.required else ''})"
            for a in schema.attributes
        )
        lines.append(f"  attributes: {attrs}")
    if schema.indexes:
        idx = ", ".join(f"{i.key}({','.join(i.attributes)})" for i in schema.indexes)
        lines.append(f"  indexes: {idx}")
    return "\n".join(lines)


def build_schema_summary() -> str:
    """Render all collection schemas as a short text block for the LLM."""
    by_id = {s.id: s for s in SCHEMAS}
    parts: list[str] = []
    for cid in ALL_COLLECTIONS:
        schema = by_id.get(cid)
        if schema is None:
            continue
        parts.append(_format_collection(schema))
    return "\n".join(parts)


async def build_live_data_summary(
    databases: Any, database_id: str, *, max_per_collection: int = 200
) -> str:
    """Fetch a small live snapshot for collections the LLM needs to be aware of.

    Returns empty string on any error so the LLM can still answer.
    """
    from pedro.app.appwrite.repositories import _extract_docs

    snapshot_targets: list[str] = [
        "owner_profile",
        "accounts",
        "categories",
        "transactions",
        "recurring_payments",
        "goals",
        "budgets",
    ]
    chunks: list[str] = []
    for cid in snapshot_targets:
        collection_limit = 20 if cid == "transactions" else max_per_collection
        try:
            result = await _safe_list(databases, database_id, cid, collection_limit)
        except Exception as exc:
            log.warning("schema_snapshot_failed", collection=cid, error=str(exc))
            continue
        docs = _extract_docs(result)
        if not docs:
            continue
        chunks.append(f"{cid} ({len(docs)} rows):")
        for doc in docs[:collection_limit]:
            summary = _summarize_doc(cid, doc)
            if summary:
                chunks.append(f"  - {summary}")
    return "\n".join(chunks)


async def _safe_list(databases: Any, database_id: str, collection_id: str, limit: int):
    from appwrite.query import Query
    from pedro.app.appwrite.repositories import _call

    queries = [Query.limit(limit)]
    if collection_id == "transactions":
        queries.insert(0, Query.order_desc("date"))
    return await _call(
        databases.list_documents,
        database_id=database_id,
        collection_id=collection_id,
        queries=queries,
    )


def _summarize_doc(collection_id: str, doc: dict[str, Any]) -> str:
    if collection_id == "owner_profile":
        return (
            f"display_name={doc.get('displayName')!r} currency={doc.get('defaultCurrency')} "
            f"timezone={doc.get('timezone')}"
        )
    if collection_id == "accounts":
        return (
            f"id={doc.get('$id')} name={doc.get('name')!r} type={doc.get('type')} "
            f"opening_balance={doc.get('openingBalance')} default={doc.get('isDefault')}"
        )
    if collection_id == "categories":
        return f"slug={doc.get('slug')} label={doc.get('label')} kind={doc.get('kind')}"
    if collection_id == "transactions":
        return (
            f"id={doc.get('$id')} type={doc.get('type')} amount={doc.get('amount')} "
            f"{doc.get('currency')} category={doc.get('categoryId')} "
            f"merchant={doc.get('merchant')!r} date={str(doc.get('date', ''))[:10]}"
        )
    if collection_id == "recurring_payments":
        return (
            f"name={doc.get('name')!r} type={doc.get('type')} "
            f"amount={doc.get('amount')} {doc.get('currency')} "
            f"category={doc.get('categoryId')} cycle={doc.get('billingCycle')} "
            f"next_due={doc.get('nextDueDate')} status={doc.get('status')}"
        )
    if collection_id == "goals":
        return (
            f"name={doc.get('name')!r} target={doc.get('targetAmount')} "
            f"current={doc.get('currentAmount')} status={doc.get('status')}"
        )
    if collection_id == "budgets":
        return (
            f"name={doc.get('name')!r} category={doc.get('categoryId')} "
            f"amount={doc.get('amount')} period={doc.get('period')} status={doc.get('status')}"
        )
    return str({k: v for k, v in doc.items() if not k.startswith("$")})[:200]
