"""Shared Qdrant client construction.

Centralizes the URL normalization + client builder so that the app
startup (`pedro.app.main`) and the setup/teardown scripts all build
clients the same way.

The URL normalization step is required because the `qdrant_client` SDK
defaults to port 6333 regardless of URL scheme, which breaks against
Qdrant servers exposed on the standard HTTPS port 443.
"""

from __future__ import annotations

from urllib.parse import urlparse, urlunparse

from qdrant_client import QdrantClient

from pedro.app.config import Settings, get_settings


def normalize_qdrant_url(url: str) -> str:
    """Append a default port (443 for https, 6333 for http) if none is set.

    The `qdrant_client` SDK defaults to port 6333 regardless of scheme,
    which breaks against Qdrant servers exposed on the standard HTTPS
    port 443.
    """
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


def build_qdrant_client(settings: Settings | None = None) -> QdrantClient:
    """Build a Qdrant client from settings (defaulting to ``get_settings()``)."""
    s = settings or get_settings()
    if not s.qdrant_url:
        raise RuntimeError(
            "QDRANT_URL is not set. Add it to your .env (e.g. QDRANT_URL=http://localhost:6333)."
        )
    return QdrantClient(
        url=normalize_qdrant_url(s.qdrant_url),
        api_key=s.qdrant_api_key or None,
    )


__all__ = ["normalize_qdrant_url", "build_qdrant_client"]
