import asyncio
import os

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

from pedro.app.appwrite.ids import COLLECTION_CATEGORIES
from pedro.app.appwrite.seed import SEED_CATEGORIES, seed_categories
from pedro.app.tests.stubs import StubDatabases


def test_seed_categories_creates_system_rows_once() -> None:
    async def run() -> None:
        db = StubDatabases()
        created = await seed_categories(db, "pedro_prod")
        assert created == len(SEED_CATEGORIES)
        rows = [d for (c, _), d in db.docs.items() if c == COLLECTION_CATEGORIES]
        assert len(rows) == len(SEED_CATEGORIES)
        created_again = await seed_categories(db, "pedro_prod")
        assert created_again == 0
        rows_again = [d for (c, _), d in db.docs.items() if c == COLLECTION_CATEGORIES]
        assert len(rows_again) == len(SEED_CATEGORIES)

    asyncio.run(run())
