"""Set up the Appwrite database, collections, attributes, and indexes.

Reads connection settings from `.env` (via `pedro.app.config`).

Usage:
    python -m pedro.app.scripts.setup_appwrite [--dry-run] [--verbose]

What it does:
    1. Ensures the database exists (creates it if missing).
    2. For each collection in `SCHEMAS`:
       - Creates the collection if missing.
       - Creates any missing attributes (string / integer / float / boolean / datetime).
       - Creates any missing indexes.
    3. Logs a summary of created vs. existing resources.

This script is idempotent — running it twice is a no-op. The migration
runner in `pedro.app.appwrite.migrations` is the same code path used
by the app at startup.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime, timezone

from appwrite.services.databases import Databases

from pedro.app.appwrite.client import get_databases
from pedro.app.appwrite.migrations import (
    ensure_attributes,
    ensure_collection,
    ensure_database,
    ensure_indexes,
    list_attribute_keys,
    list_collection_ids,
    list_index_keys,
)
from pedro.app.appwrite.schemas import SCHEMAS
from pedro.app.appwrite.seed import seed_categories
from pedro.app.config import get_settings
from pedro.app.logging_config import configure_logging, get_logger

log = get_logger("pedro.scripts.setup")


async def _report(database_id: str) -> dict[str, int]:
    """Return counts of (collections, attributes, indexes) currently in Appwrite."""
    db = get_databases()
    cols = await list_collection_ids(db, database_id)
    attr_total = 0
    index_total = 0
    for cid in cols:
        attr_total += len(await list_attribute_keys(db, database_id, cid))
        index_total += len(await list_index_keys(db, database_id, cid))
    return {"collections": len(cols), "attributes": attr_total, "indexes": index_total}


async def _setup(databases: Databases, *, dry_run: bool = False, verbose: bool = False) -> int:
    settings = get_settings()
    database_id = settings.appwrite_database_id

    print(f"Appwrite endpoint: {settings.appwrite_endpoint}")
    print(f"Appwrite project:  {settings.appwrite_project_id}")
    print(f"Database id:       {database_id}")
    print(f"Mode:              {'dry-run' if dry_run else 'live'}")
    print()

    if dry_run:
        existing = await list_collection_ids(databases, database_id)
        to_create = [s.id for s in SCHEMAS if s.id not in existing]
        print(f"DRY RUN — no changes will be written.")
        print(f"  Collections already present: {len(existing)}")
        print(f"  Collections to create:        {len(to_create)}")
        for cid in to_create:
            schema = next(s for s in SCHEMAS if s.id == cid)
            print(f"    + {cid} ({len(schema.attributes)} attrs, {len(schema.indexes)} idx)")
        for s in SCHEMAS:
            if s.id in existing:
                existing_attr = await list_attribute_keys(databases, database_id, s.id)
                existing_idx = await list_index_keys(databases, database_id, s.id)
                missing_a = [a.key for a in s.attributes if a.key not in existing_attr]
                missing_i = [i.key for i in s.indexes if i.key not in existing_idx]
                if missing_a or missing_i:
                    print(f"  ~ {s.id}: would add {len(missing_a)} attrs, {len(missing_i)} indexes")
        return 0

    await ensure_database(databases)
    print(f"  database: {database_id}")

    for schema in SCHEMAS:
        before_attrs = await list_attribute_keys(databases, database_id, schema.id)
        before_idx = await list_index_keys(databases, database_id, schema.id)
        await ensure_collection(databases, database_id, schema)
        after_attrs = await list_attribute_keys(databases, database_id, schema.id)
        after_idx = await list_index_keys(databases, database_id, schema.id)
        new_attrs = len(after_attrs) - len(before_attrs)
        new_idx = len(after_idx) - len(before_idx)
        marker = "  ok  " if new_attrs == 0 and new_idx == 0 else "  +   "
        print(
            f"{marker} {schema.id:<28} "
            f"attrs: {len(after_attrs):>2}/{len(schema.attributes)} "
            f"indexes: {len(after_idx):>2}/{len(schema.indexes)} "
            f"(+{new_attrs} attrs, +{new_idx} idx)"
        )
        if verbose:
            for a in schema.attributes:
                tag = "new" if a.key not in before_attrs else "ok"
                print(f"        attr  {a.key:<24} [{tag}] {a.type}")
            for i in schema.indexes:
                tag = "new" if i.key not in before_idx else "ok"
                print(
                    f"        idx   {i.key:<24} [{tag}] "
                    f"{i.type}({','.join(i.attributes)})"
                )

    seeded = await seed_categories(databases, database_id)
    print(f"  ok   categories seed            created: {seeded}")

    print()
    summary = await _report(database_id)
    print(
        f"Done at {datetime.now(timezone.utc).isoformat(timespec='seconds')} — "
        f"{summary['collections']} collections, "
        f"{summary['attributes']} attributes, "
        f"{summary['indexes']} indexes."
    )
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="setup_appwrite",
        description="Create/upgrade Appwrite database, collections, attributes, indexes.",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would change without writing anything.",
    )
    p.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="List every attribute and index with new/ok status.",
    )
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    args = _parse_args(argv if argv is not None else sys.argv[1:])
    try:
        return asyncio.run(_setup(get_databases(), dry_run=args.dry_run, verbose=args.verbose))
    except Exception as exc:
        log.error("setup_failed", error=str(exc))
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
