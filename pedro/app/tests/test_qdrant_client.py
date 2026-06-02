"""Tests for the shared Qdrant client builder."""

from __future__ import annotations

import os
from unittest.mock import patch

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

from pedro.app.agent.qdrant_client import build_qdrant_client, normalize_qdrant_url


class TestNormalizeQdrantUrl:
    def test_https_without_port_gets_443(self) -> None:
        assert normalize_qdrant_url("https://rag.example.com") == "https://rag.example.com:443"

    def test_http_without_port_gets_6333(self) -> None:
        assert normalize_qdrant_url("http://localhost") == "http://localhost:6333"

    def test_explicit_https_port_unchanged(self) -> None:
        assert normalize_qdrant_url("https://rag.example.com:8443") == "https://rag.example.com:8443"

    def test_explicit_http_port_unchanged(self) -> None:
        assert normalize_qdrant_url("http://localhost:6334") == "http://localhost:6334"

    def test_unknown_scheme_returned_unchanged(self) -> None:
        assert normalize_qdrant_url("grpc://example.com") == "grpc://example.com"

    def test_userinfo_preserved(self) -> None:
        out = normalize_qdrant_url("https://user:pass@rag.example.com")
        assert out == "https://user:pass@rag.example.com:443"

    def test_existing_443_not_duplicated(self) -> None:
        assert normalize_qdrant_url("https://rag.example.com:443") == "https://rag.example.com:443"

    def test_live_env_value(self) -> None:
        assert normalize_qdrant_url("https://rag.forgelabspro.com") == "https://rag.forgelabspro.com:443"


class TestBuildQdrantClient:
    def test_uses_normalized_url(self) -> None:
        from pedro.app.config import Settings

        settings = Settings(qdrant_url="https://rag.example.com", qdrant_api_key="k")
        with patch("pedro.app.agent.qdrant_client.QdrantClient") as mock:
            build_qdrant_client(settings)
            kwargs = mock.call_args.kwargs
            assert kwargs["url"] == "https://rag.example.com:443"
            assert kwargs["api_key"] == "k"

    def test_passes_none_api_key_when_blank(self) -> None:
        from pedro.app.config import Settings

        settings = Settings(qdrant_url="http://localhost", qdrant_api_key="")
        with patch("pedro.app.agent.qdrant_client.QdrantClient") as mock:
            build_qdrant_client(settings)
            assert mock.call_args.kwargs["api_key"] is None

    def test_raises_when_url_missing(self) -> None:
        from pedro.app.config import Settings

        settings = Settings(qdrant_url="", qdrant_api_key="")
        try:
            build_qdrant_client(settings)
        except RuntimeError as exc:
            assert "QDRANT_URL" in str(exc)
        else:
            raise AssertionError("expected RuntimeError")
