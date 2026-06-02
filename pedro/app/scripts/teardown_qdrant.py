"""Tear down the Qdrant memory collection (or just its points).

Reads connection settings from `.env` (via `pedro.app.config`).

Usage:
    python -m pedro.app.scripts.teardown_qdrant [--yes] [--keep-collection]
                                                 [--only-points] [--dry-run]

By default the script:
    1. Asks for confirmation (skipped with --yes).
    2. Scrolls every point in the collection and deletes them in batches.
    3. Drops the collection.

With `--keep-collection`, the collection itself is preserved; only its
points are deleted. With `--only-points`, this is also the behavior
(alias).

With `--dry-run`, the script prints what it would delete and exits 0.

This is a destructive operation. There is no undo. Use with care.
"""

from __future__ import annotations

import argparse
import sys
from typing import Any

from qdrant_client import QdrantClient
from qdrant_client.http.exceptions import UnexpectedResponse
from qdrant_client.models import PointIdsList

from pedro.app.config import get_settings
from pedro.app.logging_config import configure_logging, get_logger

log = get_logger("pedro.scripts.teardown_qdrant")

PAGE_SIZE = 100


def _build_client() -> QdrantClient:
    settings = get_settings()
    if not settings.qdrant_url:
        raise RuntimeError(
            "QDRANT_URL is not set. Add it to your .env (e.g. QDRANT_URL=http://localhost:6333)."
        )
    return QdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key or None)


def _collection_exists(client: QdrantClient, name: str) -> bool:
    return name in {c.name for c in client.get_collections().collections}


def _scroll_all_point_ids(
    client: QdrantClient, collection_name: str, *, page_size: int = PAGE_SIZE
) -> list[str]:
    """Paginate through every point and return their ids in insertion order."""
    ids: list[str] = []
    offset: Any = None
    while True:
        kwargs: dict[str, Any] = {
            "collection_name": collection_name,
            "limit": page_size,
            "with_payload": False,
            "with_vectors": False,
        }
        if offset is not None:
            kwargs["offset"] = offset
        records, next_offset = client.scroll(**kwargs)
        if not records:
            break
        ids.extend(str(r.id) for r in records)
        if next_offset is None or len(records) < page_size:
            break
        offset = next_offset
    return ids


def _delete_point_batches(
    client: QdrantClient,
    collection_name: str,
    ids: list[str],
    *,
    page_size: int = PAGE_SIZE,
) -> int:
    deleted = 0
    for i in range(0, len(ids), page_size):
        chunk = ids[i : i + page_size]
        try:
            client.delete(
                collection_name=collection_name,
                points_selector=PointIdsList(points=chunk),
                wait=True,
            )
            deleted += len(chunk)
        except Exception as exc:
            log.warning(
                "teardown_qdrant.delete_batch_failed",
                start=i,
                size=len(chunk),
                error=str(exc),
            )
    return deleted


def _confirm(prompt: str) -> bool:
    try:
        answer = input(f"{prompt} [yes/no]: ").strip().lower()
    except EOFError:
        return False
    return answer in {"yes", "y"}


def _teardown(
    client: QdrantClient,
    *,
    yes: bool = False,
    keep_collection: bool = False,
    dry_run: bool = False,
) -> int:
    settings = get_settings()
    collection_name = settings.qdrant_collection

    print(f"Qdrant url:        {settings.qdrant_url}")
    print(f"Collection:        {collection_name}")
    print(f"Mode:              {'dry-run' if dry_run else 'live'}")
    print()

    if not _collection_exists(client, collection_name):
        print(f"Collection '{collection_name}' does not exist — nothing to do.")
        return 0

    try:
        total_points = client.count(collection_name=collection_name, exact=True).count
    except Exception as exc:
        log.warning("teardown_qdrant.count_failed", error=str(exc))
        total_points = -1

    print("This will delete:")
    print(f"  - {total_points} point(s) in '{collection_name}'")
    if not keep_collection:
        print(f"  - The collection itself")
    print()

    if not yes and not dry_run:
        if not _confirm("Type 'yes' to confirm"):
            print("Aborted.")
            return 0

    if dry_run:
        print(
            f"  DRY  {collection_name:<28} would delete {total_points} points"
            + ("" if keep_collection else " + drop the collection")
        )
        print(
            f"\nDRY RUN — would delete {total_points} points from "
            f"'{collection_name}'"
            + ("" if keep_collection else " and drop the collection")
            + "."
        )
        return 0

    ids = _scroll_all_point_ids(client, collection_name)
    deleted = _delete_point_batches(client, collection_name, ids)
    print(f"  ok   {collection_name:<28} deleted {deleted}/{len(ids)} points")

    if not keep_collection:
        try:
            client.delete_collection(collection_name=collection_name)
            print(f"  ok   {collection_name:<28} collection dropped")
        except UnexpectedResponse as exc:
            log.warning("teardown_qdrant.drop_failed", error=str(exc))
            print(f"  FAIL {collection_name:<28} {exc}", file=sys.stderr)
            return 1

    print(
        f"\nTeardown complete: {deleted} points removed"
        + ("" if keep_collection else f", collection '{collection_name}' dropped")
        + "."
    )
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="teardown_qdrant",
        description="Delete Pedro's Qdrant memory points and/or collection. DESTRUCTIVE.",
    )
    p.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="Skip the interactive confirmation prompt.",
    )
    p.add_argument(
        "--keep-collection",
        action="store_true",
        help="Delete points but keep the collection itself.",
    )
    p.add_argument(
        "--only-points",
        action="store_true",
        help="Alias for --keep-collection (delete points only).",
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
    keep = args.keep_collection or args.only_points
    try:
        client = _build_client()
    except Exception as exc:
        log.error("teardown_qdrant.client_init_failed", error=str(exc))
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    try:
        return _teardown(
            client,
            yes=args.yes,
            keep_collection=keep,
            dry_run=args.dry_run,
        )
    except Exception as exc:
        log.error("teardown_qdrant_failed", error=str(exc))
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
