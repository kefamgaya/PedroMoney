from datetime import datetime, timezone

from appwrite.id import ID
from appwrite.services.databases import Databases

from pedro.app.appwrite.ids import COLLECTION_CATEGORIES
from pedro.app.appwrite.repositories import _call
from pedro.app.appwrite.repositories import CategoriesRepository
from pedro.app.logging_config import get_logger

log = get_logger("pedro.seed")


SEED_CATEGORIES: list[dict] = [
    {"slug": "food", "label": "Food", "icon": "fork", "kind": "expense"},
    {"slug": "transport", "label": "Transport", "icon": "car", "kind": "expense"},
    {"slug": "rent", "label": "Rent", "icon": "home", "kind": "expense"},
    {"slug": "entertainment", "label": "Entertainment", "icon": "film", "kind": "expense"},
    {"slug": "shopping", "label": "Shopping", "icon": "bag", "kind": "expense"},
    {"slug": "utilities", "label": "Utilities", "icon": "bolt", "kind": "expense"},
    {"slug": "health", "label": "Health", "icon": "heart", "kind": "expense"},
    {"slug": "other_expense", "label": "Other", "icon": "dot", "kind": "expense"},
    {"slug": "salary", "label": "Salary", "icon": "wallet", "kind": "income"},
    {"slug": "gift", "label": "Gift", "icon": "gift", "kind": "income"},
    {"slug": "other_income", "label": "Other Income", "icon": "dot", "kind": "income"},
    {"slug": "savings", "label": "Savings", "icon": "piggy", "kind": "expense"},
]


async def seed_categories(databases: Databases, database_id: str) -> int:
    repo = CategoriesRepository(databases, database_id)
    now = datetime.now(timezone.utc).isoformat()
    created = 0
    for cat in SEED_CATEGORIES:
        existing = await _find_by_slug(databases, database_id, cat["slug"])
        if existing:
            continue
        await repo.create(
            {
                "slug": cat["slug"],
                "label": cat["label"],
                "icon": cat["icon"],
                "kind": cat["kind"],
                "isSystem": True,
                "createdAt": now,
            }
        )
        created += 1
    log.info("seeded_categories", created=created, total=len(SEED_CATEGORIES))
    return created


async def _find_by_slug(databases: Databases, database_id: str, slug: str) -> dict | None:
    from appwrite.query import Query

    result = await _call(
        databases.list_documents,
        database_id=database_id,
        collection_id=COLLECTION_CATEGORIES,
        queries=[Query.equal("slug", slug)],
    )
    docs = result.get("documents", []) if isinstance(result, dict) else getattr(result, "documents", [])
    return docs[0] if docs else None


async def run_seed(databases: Databases | None = None) -> None:
    if databases is None:
        from pedro.app.appwrite.client import get_databases
        from pedro.app.config import get_settings

        databases = get_databases()
        database_id = get_settings().appwrite_database_id
    else:
        from pedro.app.config import get_settings

        database_id = get_settings().appwrite_database_id

    await seed_categories(databases, database_id)


if __name__ == "__main__":
    import asyncio

    from pedro.app.logging_config import configure_logging

    configure_logging()
    asyncio.run(run_seed())
