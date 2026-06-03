"""Ensure finance-intelligence collections exist in Appwrite.

Creates or updates the collections added for Pedro's smarter finance layer:
- accounts
- correction_rules

This is a focused wrapper around the main Appwrite setup path so you can
upgrade only the new collections without re-walking everything manually.

Usage:
    python -m pedro.app.scripts.setup_finance_intelligence [--dry-run]
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from pedro.app.appwrite.client import get_databases
from pedro.app.appwrite.migrations import ensure_attributes, ensure_collection, ensure_indexes
from pedro.app.appwrite.schemas import SCHEMAS
from pedro.app.config import get_settings

TARGET_COLLECTIONS = {"accounts", "correction_rules"}


async def _setup(*, dry_run: bool = False) -> int:
    db = get_databases()
    settings = get_settings()
    database_id = settings.appwrite_database_id
    targets = [schema for schema in SCHEMAS if schema.id in TARGET_COLLECTIONS]

    print(f"Database id: {database_id}")
    print(f"Mode: {'dry-run' if dry_run else 'live'}")
    print()

    for schema in targets:
        if dry_run:
            print(f"would ensure {schema.id}: {len(schema.attributes)} attrs, {len(schema.indexes)} idx")
            continue
        await ensure_collection(db, database_id, schema)
        await ensure_attributes(db, database_id, schema.id, schema.attributes)
        await ensure_indexes(db, database_id, schema.id, schema.indexes)
        print(f"ok {schema.id}: ensured {len(schema.attributes)} attrs and {len(schema.indexes)} indexes")
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="setup_finance_intelligence")
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv if argv is not None else sys.argv[1:])
    return asyncio.run(_setup(dry_run=args.dry_run))


if __name__ == "__main__":
    raise SystemExit(main())
