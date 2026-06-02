"""Set up the Qdrant collection and payload indexes for Pedro's memory.

Reads connection settings from `.env` (via `pedro.app.config`).

Usage:
    python -m pedro.app.scripts.setup_qdrant [--dry-run] [--verbose]

What it does:
    1. Ensures the memory collection exists with cosine distance and the
       configured embedding dimension (default 1536).
    2. Ensures payload indexes for `kind`, `content_hash`, `created_at`.

This script is idempotent — running it twice is a no-op. The bootstrap
helper in `pedro.app.agent.memory_bootstrap` is the same code path used
by the app at startup.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone

from qdrant_client import QdrantClient

from pedro.app.agent.memory_bootstrap import _ensure_payload_indexes
from pedro.app.config import get_settings
from pedro.app.logging_config import configure_logging, get_logger

log = get_logger("pedro.scripts.setup_qdrant")


def _build_client() -> QdrantClient:
    settings = get_settings()
    if not settings.qdrant_url:
        raise RuntimeError(
            "QDRANT_URL is not set. Add it to your .env (e.g. QDRANT_URL=http://localhost:6333)."
        )
    return QdrantClient(
        url=_normalize_url(settings.qdrant_url),
        api_key=settings.qdrant_api_key or None,
    )


def _normalize_url(url: str) -> str:
    """Append a default port (443 for https, 6333 for http) if none is set.

    The `qdrant_client` SDK defaults to port 6333 regardless of scheme,
    which breaks against Qdrant servers exposed on the standard HTTPS
    port 443.
    """
    from urllib.parse import urlparse, urlunparse

    parsed = urlparse(url)
    if parsed.port is not None:
        return url
    if parsed.scheme == "https":
        default_port = 443
    elif parsed.scheme == "http":
        default_port = 6333
    else:
        return url
    netloc = parsed.hostname or ""
    if parsed.username:
        userinfo = parsed.username
        if parsed.password:
            userinfo += f":{parsed.password}"
        netloc = f"{userinfo}@{netloc}"
    netloc = f"{netloc}:{default_port}"
    return urlunparse(parsed._replace(netloc=netloc))


def _existing_collection_names(client: QdrantClient) -> set[str]:
    return {c.name for c in client.get_collections().collections}


def _report(client: QdrantClient, *, collection_name: str) -> dict[str, int]:
    """Return counts of (points, payload_indexes) for the memory collection."""
    try:
        count = client.count(collection_name=collection_name, exact=True).count
    except Exception as exc:
        log.warning("setup_qdrant.count_failed", error=str(exc))
        count = -1
    try:
        info = client.get_collection(collection_name=collection_name)
        indexes = len(getattr(info, "payload_schema", {}) or {})
    except Exception as exc:
        log.warning("setup_qdrant.get_collection_failed", error=str(exc))
        indexes = 0
    return {"points": count, "payload_indexes": indexes}


def _setup(
    client: QdrantClient, *, dry_run: bool = False, verbose: bool = False
) -> int:
    settings = get_settings()
    collection_name = settings.qdrant_collection
    dim = settings.embedding_dim

    print(f"Qdrant url:        {settings.qdrant_url}")
    print(f"Collection:        {collection_name}")
    print(f"Vector dim:        {dim}")
    print(f"Distance:          COSINE")
    print(f"Mode:              {'dry-run' if dry_run else 'live'}")
    print()

    existing = _existing_collection_names(client)
    if dry_run:
        print("DRY RUN — no changes will be written.")
        if collection_name in existing:
            print(f"  Collection '{collection_name}' already exists (no-op).")
            summary = _report(client, collection_name=collection_name)
            print(
                f"  Current state: {summary['points']} points, "
                f"{summary['payload_indexes']} payload indexes."
            )
        else:
            print(
                f"  Would create collection '{collection_name}' "
                f"(dim={dim}, distance=COSINE) with 3 payload indexes: "
                f"kind, content_hash, created_at."
            )
            if verbose:
                print("    vectors:")
                print(f"      size:     {dim}")
                print(f"      distance: COSINE")
                print("    payload indexes:")
                print("      kind          KEYWORD")
                print("      content_hash  KEYWORD")
                print("      created_at    DATETIME")
        return 0

    from qdrant_client.http.exceptions import UnexpectedResponse
    from qdrant_client.models import Distance, VectorParams

    created = False
    if collection_name in existing:
        print(f"  ok   {collection_name:<28} already exists")
    else:
        try:
            client.create_collection(
                collection_name=collection_name,
                vectors_config=VectorParams(size=dim, distance=Distance.COSINE),
            )
            created = True
            print(f"  +    {collection_name:<28} created (dim={dim}, cosine)")
        except UnexpectedResponse as exc:
            log.warning("setup_qdrant.create_failed", error=str(exc))
            print(f"  FAIL {collection_name:<28} {exc}", file=sys.stderr)
            return 1

    if created or collection_name not in existing:
        _ensure_payload_indexes(client, collection_name=collection_name)
        if verbose:
            print("    payload indexes:")
            print("      kind          KEYWORD")
            print("      content_hash  KEYWORD")
            print("      created_at    DATETIME")

    print()
    summary = _report(client, collection_name=collection_name)
    print(
        f"Done at {datetime.now(timezone.utc).isoformat(timespec='seconds')} — "
        f"{summary['points']} points, {summary['payload_indexes']} payload indexes."
    )
    return 0


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="setup_qdrant",
        description="Create/verify the Pedro Qdrant memory collection and payload indexes.",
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
        help="Print vector config and payload index details.",
    )
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    args = _parse_args(argv if argv is not None else sys.argv[1:])
    try:
        client = _build_client()
    except Exception as exc:
        log.error("setup_qdrant.client_init_failed", error=str(exc))
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    try:
        return _setup(client, dry_run=args.dry_run, verbose=args.verbose)
    except Exception as exc:
        log.error("setup_qdrant_failed", error=str(exc))
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
