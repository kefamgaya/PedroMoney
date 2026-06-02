import json
import os

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

from appwrite.query import Query  # noqa: E402

from pedro.app.appwrite.audit import log_mutation  # noqa: E402
from pedro.app.appwrite.repositories import (  # noqa: E402
    BudgetsRepository,
    CategoriesRepository,
    GoalsRepository,
    MemoriesRepository,
    OwnerProfileRepository,
    ScheduledMessagesRepository,
    SettingsRepository,
    TransactionsRepository,
    write_audit_log,
)
from pedro.app.tests.stubs import StubDatabases  # noqa: E402


def _query_method(q: str) -> str:
    try:
        return json.loads(q).get("method", "")
    except Exception:
        return ""


def test_owner_profile_create_and_get_or_create() -> None:
    import asyncio

    async def run() -> None:
        db = StubDatabases()
        repo = OwnerProfileRepository(db, "pedro_prod")
        doc = await repo.get_or_create(
            {
                "telegramUserId": "u1",
                "telegramChatId": "123456",
                "displayName": "Pedro",
            }
        )
        assert doc["telegramChatId"] == "123456"
        again = await repo.get_or_create(
            {"telegramUserId": "u1", "telegramChatId": "123456", "displayName": "X"}
        )
        assert again["$id"] == doc["$id"]

    asyncio.run(run())


def test_settings_upsert_default() -> None:
    import asyncio

    async def run() -> None:
        db = StubDatabases()
        repo = SettingsRepository(db, "pedro_prod")
        assert await repo.get_default() is None
        created = await repo.upsert_default({"roastLevel": 4})
        assert created["roastLevel"] == 4
        updated = await repo.upsert_default({"roastLevel": 5})
        assert updated["$id"] == created["$id"]
        assert updated["roastLevel"] == 5

    asyncio.run(run())


def test_transactions_create_and_list() -> None:
    import asyncio

    async def run() -> None:
        db = StubDatabases()
        repo = TransactionsRepository(db, "pedro_prod")
        await repo.create(
            {"type": "expense", "amount": 45000, "currency": "TZS", "date": "2026-06-01"}
        )
        await repo.create(
            {"type": "income", "amount": 1200000, "currency": "TZS", "date": "2026-06-01"}
        )
        items = await repo.list()
        assert len(items) == 2
        await repo.list_in_range("2026-05-01", "2026-06-30")
        assert db.last_queries is not None
        methods = {_query_method(q) for q in db.last_queries}
        assert "greaterThanEqual" in methods
        assert "lessThanEqual" in methods
        assert "orderDesc" in methods

    asyncio.run(run())


def test_categories_get_by_slug() -> None:
    import asyncio

    async def run() -> None:
        db = StubDatabases()
        repo = CategoriesRepository(db, "pedro_prod")
        await repo.create({"slug": "food", "label": "Food", "kind": "expense"})
        hit = await repo.get_by_slug("food")
        assert hit is not None
        miss = await repo.get_by_slug("nope")
        assert miss is None

    asyncio.run(run())


def test_budgets_list_active_uses_query() -> None:
    import asyncio

    async def run() -> None:
        db = StubDatabases()
        repo = BudgetsRepository(db, "pedro_prod")
        await repo.list_active()
        assert db.last_queries is not None

    asyncio.run(run())


def test_goals_list_active_uses_query() -> None:
    import asyncio

    async def run() -> None:
        db = StubDatabases()
        repo = GoalsRepository(db, "pedro_prod")
        await repo.list_active()
        assert db.last_queries is not None

    asyncio.run(run())


def test_memories_top_recent() -> None:
    import asyncio

    async def run() -> None:
        db = StubDatabases()
        repo = MemoriesRepository(db, "pedro_prod")
        await repo.create({"kind": "preference", "content": "light roasts", "importance": 5})
        await repo.create({"kind": "habit", "content": "skip coffee", "importance": 3})
        items = await repo.top_recent(limit=5)
        assert len(items) == 2
        assert db.last_queries is not None

    asyncio.run(run())


def test_scheduled_messages_list_due() -> None:
    import asyncio

    async def run() -> None:
        db = StubDatabases()
        repo = ScheduledMessagesRepository(db, "pedro_prod")
        await repo.create(
            {
                "scheduledFor": "2026-06-01T08:00:00Z",
                "status": "pending",
                "kind": "greeting",
            }
        )
        items = await repo.list_due("2026-06-01T09:00:00Z")
        assert len(items) == 1

    asyncio.run(run())


def test_audit_log_sync_helper() -> None:
    import asyncio

    async def run() -> None:
        db = StubDatabases()
        doc = await log_mutation(
            db,
            "pedro_prod",
            entity_type="transaction",
            entity_id="tx_1",
            action="create",
            changes={"amount": 45000},
        )
        assert doc["entityType"] == "transaction"
        assert doc["action"] == "create"
        assert "amount" in doc["changes"]

    asyncio.run(run())


def test_audit_log_write_helper_sync() -> None:
    import asyncio

    async def run() -> None:
        db = StubDatabases()
        doc = await write_audit_log(
            db,
            "pedro_prod",
            entity_type="settings",
            entity_id="default",
            action="update",
        )
        assert doc["entityType"] == "settings"
        assert doc["actor"] == "pedro-bot"

    asyncio.run(run())
