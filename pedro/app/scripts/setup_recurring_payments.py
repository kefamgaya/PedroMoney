"""Create or upgrade only the recurring_payments Appwrite collection.

Reads connection settings from `.env` (via `pedro.app.config`).

Usage:
    python -m pedro.app.scripts.setup_recurring_payments [--dry-run] [--verbose]

This is a narrow helper for operators who want to add the recurring
payments schema without re-running the full Appwrite setup script.
"""

from __future__ import annotations

import argparse
import asyncio
import sys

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
from pedro.app.appwrite.schemas import CollectionSchema, SCHEMAS
from pedro.app.config import get_settings
from pedro.app.logging_config import configure_logging, get_logger

log = get_logger("pedro.scripts.setup_recurring_payments")


def _schema() -> CollectionSchema:
    for schema in SCHEMAS:
        if schema.id == "recurring_payments":
            return schema
    raise RuntimeError("recurring_payments schema not found")


async def _setup(*, dry_run: bool = False, verbose: bool = False) -> int:
    databases = get_databases()
    settings = get_settings()
    database_id = settings.appwrite_database_id
    schema = _schema()

    print(f"Appwrite endpoint: {settings.appwrite_endpoint}")
    print(f"Appwrite project:  {settings.appwrite_project_id}")
    print(f"Database id:       {database_id}")
    print(f"Collection:        {schema.id}")
    print(f"Mode:              {'dry-run' if dry_run else 'live'}")
    print()

    await ensure_database(databases)
    existing_cols = await list_collection_ids(databases, database_id)
    existing_attrs = await list_attribute_keys(databases, database_id, schema.id)
    existing_idx = await list_index_keys(databases, database_id, schema.id)

    if dry_run:
        if schema.id not in existing_cols:
            print(f"DRY RUN — would create collection '{schema.id}'.")
        missing_attrs = [a.key for a in schema.attributes if a.key not in existing_attrs]
        missing_idx = [i.key for i in schema.indexes if i.key not in existing_idx]
        print(f"  missing attrs:   {len(missing_attrs)}")
        print(f"  missing indexes: {len(missing_idx)}")
        if verbose:
            for key in missing_attrs:
                print(f"    + attr {key}")
            for key in missing_idx:
                print(f"    + idx  {key}")
        return 0

    await ensure_collection(databases, database_id, schema)
    await ensure_attributes(databases, database_id, schema)
    await ensure_indexes(databases, database_id, schema)
    print(f"ok   {schema.id} ready ({len(schema.attributes)} attrs, {len(schema.indexes)} indexes)")
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="setup_recurring_payments",
        description="Create/upgrade the recurring_payments Appwrite collection.",
    )
    p.add_argument("--dry-run", action="store_true", help="Show what would change without writing.")
    p.add_argument("--verbose", "-v", action="store_true", help="List missing attrs/indexes.")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    args = _parse_args(argv if argv is not None else sys.argv[1:])
    try:
        return asyncio.run(_setup(dry_run=args.dry_run, verbose=args.verbose))
    except Exception as exc:
        log.error("setup_recurring_payments_failed", error=str(exc))
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
