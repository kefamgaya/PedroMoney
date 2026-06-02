"""Tear down the Appwrite database (or just its collections).

Reads connection settings from `.env` (via `pedro.app.config`).

Usage:
    python -m pedro.app.scripts.teardown_appwrite [--yes] [--keep-database]
                                                  [--only-collections] [--dry-run]

By default the script:
    1. Asks for confirmation (skipped with --yes).
    2. Deletes every document in every Pedro collection.
    3. Deletes every collection.

With `--keep-database`, the database itself is preserved.
Without it, the database is also deleted.

With `--only-collections`, only the collections + documents are removed;
the database is left intact (same as `--keep-database`).

With `--dry-run`, the script prints what it would delete and exits 0.

This is a destructive operation. There is no undo. Use with care.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from typing import Any

from appwrite.services.databases import Databases

from pedro.app.appwrite.client import get_databases
from pedro.app.appwrite.ids import ALL_COLLECTIONS
from pedro.app.appwrite.schemas import SCHEMAS
from pedro.app.config import get_settings
from pedro.app.logging_config import configure_logging, get_logger

log = get_logger("pedro.scripts.teardown")

PAGE_SIZE = 100


def _confirm(prompt: str) -> bool:
    try:
        answer = input(f"{prompt} [yes/no]: ").strip().lower()
    except EOFError:
        return False
    return answer in {"yes", "y"}


async def _list_all_documents(
    databases: Databases, database_id: str, collection_id: str
) -> list[dict[str, Any]]:
    """Paginate through every document in a collection."""
    from appwrite.query import Query
    from pedro.app.appwrite.repositories import _call, _extract_docs

    docs: list[dict[str, Any]] = []
    offset = 0
    while True:
        result = await _call(
            databases.list_documents,
            database_id=database_id,
            collection_id=collection_id,
            queries=[Query.limit(PAGE_SIZE), Query.offset(offset)],
        )
        page = _extract_docs(result)
        if not page:
            break
        docs.extend(page)
        if len(page) < PAGE_SIZE:
            break
        offset += PAGE_SIZE
    return docs


async def _delete_documents(
    databases: Databases, database_id: str, collection_id: str, doc_ids: list[str]
) -> int:
    from pedro.app.appwrite.repositories import _call

    deleted = 0
    for doc_id in doc_ids:
        try:
            await _call(
                databases.delete_document,
                database_id=database_id,
                collection_id=collection_id,
                document_id=doc_id,
            )
            deleted += 1
        except Exception as exc:
            log.warning(
                "teardown.delete_doc_failed",
                collection_id=collection_id,
                document_id=doc_id,
                error=str(exc),
            )
    return deleted


async def _teardown(
    databases: Databases,
    *,
    yes: bool = False,
    keep_database: bool = False,
    dry_run: bool = False,
) -> int:
    settings = get_settings()
    database_id = settings.appwrite_database_id

    print(f"Appwrite endpoint: {settings.appwrite_endpoint}")
    print(f"Appwrite project:  {settings.appwrite_project_id}")
    print(f"Database id:       {database_id}")
    print(f"Mode:              {'dry-run' if dry_run else 'live'}")
    print()
    print("This will delete:")
    print(f"  - All documents in {len(ALL_COLLECTIONS)} Pedro collection(s)")
    print(f"  - The collections themselves")
    if not keep_database:
        print(f"  - The database '{database_id}'")
    print()

    if not yes and not dry_run:
        if not _confirm("Type 'yes' to confirm"):
            print("Aborted.")
            return 0

    total_docs = 0
    total_cols = 0
    for cid in ALL_COLLECTIONS:
        try:
            docs = await _list_all_documents(databases, database_id, cid)
        except Exception as exc:
            log.warning("teardown.list_failed", collection_id=cid, error=str(exc))
            continue
        total_docs += len(docs)
        if dry_run:
            print(f"  DRY  {cid:<28} would delete {len(docs)} documents, then drop collection")
            continue
        if docs:
            deleted = await _delete_documents(databases, database_id, cid, [d["$id"] for d in docs])
            print(f"  ok   {cid:<28} deleted {deleted}/{len(docs)} documents")
        else:
            print(f"  -    {cid:<28} (empty)")
        try:
            from pedro.app.appwrite.repositories import _call

            await _call(
                databases.delete_collection,
                database_id=database_id,
                collection_id=cid,
            )
            total_cols += 1
            print(f"  ok   {cid:<28} collection dropped")
        except Exception as exc:
            log.warning("teardown.delete_collection_failed", collection_id=cid, error=str(exc))
            print(f"  FAIL {cid:<28} {exc}")

    if not keep_database and not dry_run:
        try:
            from pedro.app.appwrite.repositories import _call

            await _call(databases.delete, database_id=database_id)
            print(f"\nDatabase '{database_id}' deleted.")
        except Exception as exc:
            log.warning("teardown.delete_database_failed", error=str(exc))
            print(f"\nDatabase delete failed: {exc}", file=sys.stderr)

    if dry_run:
        print(
            f"\nDRY RUN — would delete {total_docs} documents across "
            f"{len(ALL_COLLECTIONS)} collections"
            + ("" if keep_database else " + the database itself")
            + "."
        )
    else:
        print(
            f"\nTeardown complete: {total_docs} documents removed, "
            f"{total_cols} collections dropped."
        )
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="teardown_appwrite",
        description="Delete Pedro's Appwrite data and schema. DESTRUCTIVE.",
    )
    p.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="Skip the interactive confirmation prompt.",
    )
    p.add_argument(
        "--keep-database",
        action="store_true",
        help="Drop collections but keep the database itself.",
    )
    p.add_argument(
        "--only-collections",
        action="store_true",
        help="Alias for --keep-database (drop collections only).",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would be deleted, do not write anything.",
    )
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    args = _parse_args(argv if argv is not None else sys.argv[1:])
    keep_db = args.keep_database or args.only_collections
    try:
        return asyncio.run(
            _teardown(
                get_databases(),
                yes=args.yes,
                keep_database=keep_db,
                dry_run=args.dry_run,
            )
        )
    except Exception as exc:
        log.error("teardown_failed", error=str(exc))
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
