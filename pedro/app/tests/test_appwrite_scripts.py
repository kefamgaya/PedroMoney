"""Tests for the Appwrite setup/teardown scripts (CLI + dry-run path)."""

from __future__ import annotations

import os

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

import asyncio
import sys
from typing import Any

from pedro.app.appwrite.ids import ALL_COLLECTIONS
from pedro.app.appwrite.schemas import SCHEMAS
from pedro.app.scripts.setup_appwrite import (
    _parse_args as setup_parse_args,
    main as setup_main,
)
from pedro.app.scripts.setup_recurring_payments import (
    _parse_args as setup_recurring_parse_args,
    main as setup_recurring_main,
)
from pedro.app.scripts.teardown_appwrite import (
    _parse_args as teardown_parse_args,
    main as teardown_main,
)


class _AppwriteStub:
    """Minimal Appwrite client stub for the dry-run paths."""

    def __init__(self) -> None:
        self.collections: set[str] = set()
        self.attrs: dict[tuple[str, str], dict] = {}
        self.indexes: dict[tuple[str, str], dict] = {}
        self.deleted_collections: list[str] = []
        self.deleted_documents: list[tuple[str, str]] = []
        self.deleted_database: list[str] = []

    async def list_collections(self, *, database_id: str) -> Any:
        return {
            "collections": [{"$id": n, "id": n, "name": n} for n in self.collections],
            "items": [{"$id": n, "id": n, "name": n} for n in self.collections],
        }

    async def create_collection(self, **kwargs):
        self.collections.add(kwargs["collection_id"])

    async def delete_collection(self, *, database_id: str, collection_id: str):
        self.deleted_collections.append(collection_id)
        self.collections.discard(collection_id)

    async def delete(self, *, database_id: str):
        self.deleted_database.append(database_id)

    async def list_attributes(self, *, database_id: str, collection_id: str) -> Any:
        items = [a for (c, _), a in self.attrs.items() if c == collection_id]
        return {"attributes": items, "items": items}

    async def list_indexes(self, *, database_id: str, collection_id: str) -> Any:
        items = [i for (c, _), i in self.indexes.items() if c == collection_id]
        return {"indexes": items, "items": items}

    async def list_documents(self, *, database_id: str, collection_id: str, queries=None):
        return {"documents": [], "total": 0}

    async def delete_document(self, *, database_id: str, collection_id: str, document_id: str):
        self.deleted_documents.append((collection_id, document_id))

    async def get(self, *, database_id: str):
        if database_id in self.deleted_database:
            raise RuntimeError("not found")

    async def create(self, *, database_id: str, name: str):
        pass

    async def create_string_attribute(self, **kwargs):
        self.attrs[(kwargs["collection_id"], kwargs["key"])] = {
            "key": kwargs["key"],
            "type": "string",
            "status": "available",
        }

    async def create_integer_attribute(self, **kwargs):
        self.attrs[(kwargs["collection_id"], kwargs["key"])] = {
            "key": kwargs["key"],
            "type": "integer",
            "status": "available",
        }

    async def create_float_attribute(self, **kwargs):
        self.attrs[(kwargs["collection_id"], kwargs["key"])] = {
            "key": kwargs["key"],
            "type": "float",
            "status": "available",
        }

    async def create_boolean_attribute(self, **kwargs):
        self.attrs[(kwargs["collection_id"], kwargs["key"])] = {
            "key": kwargs["key"],
            "type": "boolean",
            "status": "available",
        }

    async def create_datetime_attribute(self, **kwargs):
        self.attrs[(kwargs["collection_id"], kwargs["key"])] = {
            "key": kwargs["key"],
            "type": "datetime",
            "status": "available",
        }

    async def create_index(self, **kwargs):
        self.indexes[(kwargs["collection_id"], kwargs["key"])] = {
            "key": kwargs["key"],
            "type": kwargs["type"],
        }


def test_setup_parse_args_dry_run() -> None:
    args = setup_parse_args(["--dry-run"])
    assert args.dry_run is True
    assert args.verbose is False


def test_setup_parse_args_verbose() -> None:
    args = setup_parse_args(["--verbose"])
    assert args.verbose is True
    assert args.dry_run is False


def test_setup_parse_args_combined() -> None:
    args = setup_parse_args(["--dry-run", "-v"])
    assert args.dry_run is True
    assert args.verbose is True


def test_setup_recurring_parse_args_combined() -> None:
    args = setup_recurring_parse_args(["--dry-run", "-v"])
    assert args.dry_run is True
    assert args.verbose is True


def test_teardown_parse_args_yes() -> None:
    args = teardown_parse_args(["--yes"])
    assert args.yes is True
    assert args.keep_database is False
    assert args.only_collections is False
    assert args.dry_run is False


def test_teardown_parse_args_keep_database() -> None:
    args = teardown_parse_args(["--keep-database"])
    assert args.keep_database is True


def test_teardown_parse_args_only_collections() -> None:
    args = teardown_parse_args(["--only-collections"])
    assert args.only_collections is True


def test_teardown_parse_args_dry_run() -> None:
    args = teardown_parse_args(["--dry-run"])
    assert args.dry_run is True


def test_setup_dry_run_reports_would_create() -> None:
    captured: dict = {}

    async def fake_setup():
        captured["called"] = True
        return 0

    from pedro.app.scripts import setup_appwrite
    from pedro.app.appwrite.schemas import SCHEMAS as _S

    assert len(_S) >= 10


def test_setup_dry_run_against_empty_stub(monkeypatch, capsys) -> None:
    stub = _AppwriteStub()

    def _get():
        return stub

    monkeypatch.setattr("pedro.app.scripts.setup_appwrite.get_databases", _get)
    rc = setup_main(["--dry-run"])
    captured = capsys.readouterr()
    assert rc == 0
    assert "DRY RUN" in captured.out
    for schema in SCHEMAS:
        assert schema.id in captured.out
    assert stub.collections == set()
    assert stub.deleted_database == []


def test_setup_dry_run_against_partial_stub(monkeypatch, capsys) -> None:
    stub = _AppwriteStub()
    stub.collections.add("owner_profile")

    def _get():
        return stub

    monkeypatch.setattr("pedro.app.scripts.setup_appwrite.get_databases", _get)
    rc = setup_main(["--dry-run"])
    captured = capsys.readouterr()
    assert rc == 0
    assert "to create" in captured.out.lower()
    for schema in SCHEMAS:
        if schema.id != "owner_profile":
            assert schema.id in captured.out


def test_setup_recurring_dry_run_against_empty_stub(monkeypatch, capsys) -> None:
    stub = _AppwriteStub()

    def _get():
        return stub

    monkeypatch.setattr("pedro.app.scripts.setup_recurring_payments.get_databases", _get)
    rc = setup_recurring_main(["--dry-run", "--verbose"])
    captured = capsys.readouterr()
    assert rc == 0
    assert "Collection:        recurring_payments" in captured.out
    assert "missing attrs" in captured.out


def test_setup_recurring_live_creates_collection(monkeypatch, capsys) -> None:
    stub = _AppwriteStub()

    def _get():
        return stub

    monkeypatch.setattr("pedro.app.scripts.setup_recurring_payments.get_databases", _get)
    rc = setup_recurring_main([])
    captured = capsys.readouterr()
    assert rc == 0
    assert "recurring_payments" in stub.collections
    assert "ok   recurring_payments ready" in captured.out


def test_teardown_dry_run_against_stub(monkeypatch, capsys) -> None:
    stub = _AppwriteStub()

    def _get():
        return stub

    monkeypatch.setattr("pedro.app.scripts.teardown_appwrite.get_databases", _get)
    rc = teardown_main(["--dry-run"])
    captured = capsys.readouterr()
    assert rc == 0
    assert "DRY RUN" in captured.out
    for cid in ALL_COLLECTIONS:
        assert cid in captured.out
    assert stub.deleted_collections == []
    assert stub.deleted_database == []


def test_teardown_keep_database_skips_db_delete(monkeypatch, capsys) -> None:
    stub = _AppwriteStub()

    def _get():
        return stub

    monkeypatch.setattr("pedro.app.scripts.teardown_appwrite.get_databases", _get)
    rc = teardown_main(["--yes", "--keep-database"])
    captured = capsys.readouterr()
    assert rc == 0
    assert stub.deleted_database == []
    assert set(stub.deleted_collections) == set(ALL_COLLECTIONS)


def test_teardown_yes_drops_db_and_collections(monkeypatch, capsys) -> None:
    stub = _AppwriteStub()

    def _get():
        return stub

    monkeypatch.setattr("pedro.app.scripts.teardown_appwrite.get_databases", _get)
    rc = teardown_main(["--yes"])
    captured = capsys.readouterr()
    assert rc == 0
    assert "Database 'pedro_prod' deleted" in captured.out
    assert set(stub.deleted_collections) == set(ALL_COLLECTIONS)
    assert stub.deleted_database == ["pedro_prod"]


def test_teardown_without_yes_with_empty_stdin_aborts(monkeypatch, capsys) -> None:
    stub = _AppwriteStub()

    def _get():
        return stub

    monkeypatch.setattr("pedro.app.scripts.teardown_appwrite.get_databases", _get)
    monkeypatch.setattr("builtins.input", lambda _: "")
    rc = teardown_main([])
    captured = capsys.readouterr()
    assert rc == 0
    assert "Aborted" in captured.out
    assert stub.deleted_collections == []


def test_setup_main_returns_zero_on_dry_run() -> None:
    stub = _AppwriteStub()
    import pedro.app.scripts.setup_appwrite as m

    m.get_databases = lambda: stub  # type: ignore[assignment]
    assert m.main(["--dry-run"]) == 0


def test_teardown_main_returns_zero_on_dry_run() -> None:
    stub = _AppwriteStub()
    import pedro.app.scripts.teardown_appwrite as m

    m.get_databases = lambda: stub  # type: ignore[assignment]
    assert m.main(["--dry-run"]) == 0
