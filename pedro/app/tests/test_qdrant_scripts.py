"""Tests for the Qdrant setup/teardown scripts (CLI + dry-run path)."""

from __future__ import annotations

import os

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

from types import SimpleNamespace

from pedro.app.scripts.setup_qdrant import (
    _parse_args as setup_parse_args,
    main as setup_main,
)
from pedro.app.scripts.teardown_qdrant import (
    _parse_args as teardown_parse_args,
    main as teardown_main,
)


class _Record:
    def __init__(self, id: str) -> None:
        self.id = id


class _QdrantStub:
    """Minimal Qdrant client stub for the dry-run + teardown paths."""

    def __init__(self) -> None:
        self.collections: set[str] = set()
        self.created: list[dict] = []
        self.deleted_collections: list[str] = []
        self.indexes: list[dict] = []
        self.points: list[str] = []
        self.deleted_batches: list[list[str]] = []
        self.fail_delete_collection: bool = False

    def get_collections(self) -> Any:
        return SimpleNamespace(
            collections=[SimpleNamespace(name=n) for n in self.collections]
        )

    def get_collection(self, *, collection_name: str) -> Any:
        return SimpleNamespace(payload_schema={f"f{i}": "x" for i in range(3)})

    def create_collection(self, *, collection_name: str, vectors_config) -> Any:
        self.collections.add(collection_name)
        self.created.append(
            {
                "name": collection_name,
                "size": vectors_config.size,
                "distance": str(vectors_config.distance),
            }
        )

    def create_payload_index(self, *, collection_name, field_name, field_schema) -> None:
        self.indexes.append(
            {"name": collection_name, "field": field_name, "schema": str(field_schema)}
        )

    def count(self, *, collection_name: str, exact: bool = True) -> Any:
        return SimpleNamespace(count=len(self.points))

    def scroll(
        self,
        *,
        collection_name: str,
        limit: int,
        offset=None,
        with_payload: bool = False,
        with_vectors: bool = False,
    ) -> Any:
        if collection_name not in self.collections:
            return ([], None)
        if offset is None:
            offset = 0
        chunk = self.points[offset : offset + limit]
        next_offset = offset + len(chunk) if len(chunk) >= limit else None
        records = [_Record(pid) for pid in chunk]
        return (records, next_offset)

    def delete(
        self,
        *,
        collection_name: str,
        points_selector,
        wait: bool = True,
    ) -> None:
        ids = list(points_selector.points)
        self.deleted_batches.append(ids)
        self.points = [p for p in self.points if p not in ids]

    def delete_collection(self, *, collection_name: str) -> None:
        if self.fail_delete_collection:
            raise RuntimeError("simulated drop failure")
        self.deleted_collections.append(collection_name)
        self.collections.discard(collection_name)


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


def test_teardown_parse_args_yes() -> None:
    args = teardown_parse_args(["--yes"])
    assert args.yes is True
    assert args.keep_collection is False
    assert args.only_points is False
    assert args.dry_run is False


def test_teardown_parse_args_keep_collection() -> None:
    args = teardown_parse_args(["--keep-collection"])
    assert args.keep_collection is True


def test_teardown_parse_args_only_points() -> None:
    args = teardown_parse_args(["--only-points"])
    assert args.only_points is True


def test_teardown_parse_args_dry_run() -> None:
    args = teardown_parse_args(["--dry-run"])
    assert args.dry_run is True


def test_setup_dry_run_against_empty_stub(monkeypatch, capsys) -> None:
    stub = _QdrantStub()

    def _build():
        return stub

    monkeypatch.setattr("pedro.app.scripts.setup_qdrant._build_client", _Build := _build)
    rc = setup_main(["--dry-run"])
    captured = capsys.readouterr()
    assert rc == 0
    assert "DRY RUN" in captured.out
    assert "pedro_memories" in captured.out
    assert "COSINE" in captured.out
    assert stub.collections == set()
    assert stub.created == []


def test_setup_dry_run_against_existing_collection(monkeypatch, capsys) -> None:
    stub = _QdrantStub()
    stub.collections.add("pedro_memories")
    stub.points = [f"p{i}" for i in range(7)]

    monkeypatch.setattr("pedro.app.scripts.setup_qdrant._build_client", lambda: stub)
    rc = setup_main(["--dry-run"])
    captured = capsys.readouterr()
    assert rc == 0
    assert "already exists" in captured.out
    assert "7 points" in captured.out
    assert stub.created == []


def test_setup_creates_collection_when_missing(monkeypatch, capsys) -> None:
    stub = _QdrantStub()

    monkeypatch.setattr("pedro.app.scripts.setup_qdrant._build_client", lambda: stub)
    rc = setup_main([])
    captured = capsys.readouterr()
    assert rc == 0
    assert "pedro_memories" in stub.collections
    assert len(stub.created) == 1
    assert stub.created[0]["name"] == "pedro_memories"
    assert stub.created[0]["size"] == 1536
    field_names = {ix["field"] for ix in stub.indexes}
    assert field_names == {
        "kind",
        "content_hash",
        "created_at",
        "role",
        "chat_id",
        "intent",
        "expires_at",
    }


def test_setup_is_idempotent(monkeypatch) -> None:
    stub = _QdrantStub()

    monkeypatch.setattr("pedro.app.scripts.setup_qdrant._build_client", lambda: stub)
    assert setup_main([]) == 0
    created_after_first = len(stub.created)
    indexes_after_first = len(stub.indexes)
    assert setup_main([]) == 0
    assert len(stub.created) == created_after_first
    assert len(stub.indexes) == indexes_after_first


def test_teardown_dry_run_against_existing(monkeypatch, capsys) -> None:
    stub = _QdrantStub()
    stub.collections.add("pedro_memories")
    stub.points = [f"p{i}" for i in range(42)]

    monkeypatch.setattr("pedro.app.scripts.teardown_qdrant._build_client", lambda: stub)
    rc = teardown_main(["--dry-run"])
    captured = capsys.readouterr()
    assert rc == 0
    assert "DRY RUN" in captured.out
    assert "42" in captured.out
    assert stub.deleted_collections == []
    assert stub.deleted_batches == []
    assert len(stub.points) == 42


def test_teardown_yes_drops_collection_and_points(monkeypatch, capsys) -> None:
    stub = _QdrantStub()
    stub.collections.add("pedro_memories")
    stub.points = [f"p{i}" for i in range(250)]

    monkeypatch.setattr("pedro.app.scripts.teardown_qdrant._build_client", lambda: stub)
    rc = teardown_main(["--yes"])
    captured = capsys.readouterr()
    assert rc == 0
    assert "pedro_memories" in stub.deleted_collections
    assert stub.points == []
    total_deleted = sum(len(b) for b in stub.deleted_batches)
    assert total_deleted == 250
    assert "collection dropped" in captured.out


def test_teardown_keep_collection_keeps_collection(monkeypatch, capsys) -> None:
    stub = _QdrantStub()
    stub.collections.add("pedro_memories")
    stub.points = [f"p{i}" for i in range(5)]

    monkeypatch.setattr("pedro.app.scripts.teardown_qdrant._build_client", lambda: stub)
    rc = teardown_main(["--yes", "--keep-collection"])
    captured = capsys.readouterr()
    assert rc == 0
    assert stub.deleted_collections == []
    assert "pedro_memories" in stub.collections
    assert stub.points == []


def test_teardown_only_points_alias(monkeypatch) -> None:
    stub = _QdrantStub()
    stub.collections.add("pedro_memories")
    stub.points = [f"p{i}" for i in range(3)]

    monkeypatch.setattr("pedro.app.scripts.teardown_qdrant._build_client", lambda: stub)
    rc = teardown_main(["--yes", "--only-points"])
    assert rc == 0
    assert stub.deleted_collections == []
    assert "pedro_memories" in stub.collections
    assert stub.points == []


def test_teardown_without_yes_with_empty_stdin_aborts(monkeypatch, capsys) -> None:
    stub = _QdrantStub()
    stub.collections.add("pedro_memories")
    stub.points = [f"p{i}" for i in range(3)]

    monkeypatch.setattr("pedro.app.scripts.teardown_qdrant._build_client", lambda: stub)
    monkeypatch.setattr("builtins.input", lambda _: "")
    rc = teardown_main([])
    captured = capsys.readouterr()
    assert rc == 0
    assert "Aborted" in captured.out
    assert stub.deleted_collections == []
    assert len(stub.points) == 3


def test_teardown_when_collection_missing_is_noop(monkeypatch, capsys) -> None:
    stub = _QdrantStub()

    monkeypatch.setattr("pedro.app.scripts.teardown_qdrant._build_client", lambda: stub)
    rc = teardown_main(["--yes"])
    captured = capsys.readouterr()
    assert rc == 0
    assert "nothing to do" in captured.out
    assert stub.deleted_collections == []


def test_setup_main_returns_zero_on_dry_run() -> None:
    stub = _QdrantStub()
    import pedro.app.scripts.setup_qdrant as m

    m._build_client = lambda: stub  # type: ignore[assignment]
    assert m.main(["--dry-run"]) == 0


def test_teardown_main_returns_zero_on_dry_run() -> None:
    stub = _QdrantStub()
    import pedro.app.scripts.teardown_qdrant as m

    m._build_client = lambda: stub  # type: ignore[assignment]
    assert m.main(["--dry-run"]) == 0
