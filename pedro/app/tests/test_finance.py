import asyncio
import os
from datetime import date, datetime, timedelta

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

from pedro.app.appwrite.ids import (  # noqa: E402
    COLLECTION_AUDIT_LOGS,
    COLLECTION_BUDGETS,
    COLLECTION_CATEGORIES,
    COLLECTION_EXPENSES,
    COLLECTION_GOALS,
    COLLECTION_INCOME,
    COLLECTION_TRANSACTIONS,
)
from pedro.app.appwrite.repositories import (  # noqa: E402
    BudgetsRepository,
    CategoriesRepository,
    GoalsRepository,
    TransactionsRepository,
)
from pedro.app.finance.budgets import BudgetsService  # noqa: E402
from pedro.app.finance.categories import (  # noqa: E402
    CategoriesService,
    CategoryNotFoundError,
)
from pedro.app.finance.goals import GoalsService  # noqa: E402
from pedro.app.finance.insights import detect_spending_anomalies  # noqa: E402
from pedro.app.finance.reports import period_summary, weekly_summary  # noqa: E402
from pedro.app.finance.schemas import (  # noqa: E402
    BudgetCreate,
    GoalCreate,
    TransactionCreate,
    TransactionType,
    TransactionUpdate,
)
from pedro.app.finance.transactions import TransactionsService  # noqa: E402
from pedro.app.tests.stubs import StubDatabases  # noqa: E402


def _run(coro):
    return asyncio.get_event_loop().run_until_complete(coro) if False else asyncio.run(coro)


def _seed_categories(db: StubDatabases) -> None:
    _run(_seed_categories_async(db))


async def _seed_categories_async(db: StubDatabases) -> None:
    for slug, label, kind in [
        ("food", "Food", "expense"),
        ("transport", "Transport", "expense"),
        ("salary", "Salary", "income"),
        ("other_expense", "Other", "expense"),
    ]:
        await db.create_document(
            "pedro_prod",
            COLLECTION_CATEGORIES,
            None,
            {"slug": slug, "label": label, "kind": kind, "isSystem": True},
        )


def _audit_count(db: StubDatabases, entity_type: str | None = None) -> int:
    if entity_type is None:
        return sum(1 for (c, _) in db.docs if c == COLLECTION_AUDIT_LOGS)
    return sum(
        1
        for (c, _), d in db.docs.items()
        if c == COLLECTION_AUDIT_LOGS and d.get("entityType") == entity_type
    )


def test_categories_resolve_and_fallback() -> None:
    db = StubDatabases()
    _seed_categories(db)
    repo = CategoriesRepository(db, "pedro_prod")
    service = CategoriesService(repo)
    cat = _run(service.resolve("food"))
    assert cat["slug"] == "food"
    fb = _run(service.resolve_or_default("nope"))
    assert fb["slug"] == "other_expense"
    try:
        _run(service.resolve("nope"))
    except CategoryNotFoundError:
        return
    raise AssertionError("expected CategoryNotFoundError")


def test_transactions_add_writes_audit_and_resolves_category() -> None:
    db = StubDatabases()
    _seed_categories(db)
    repo = TransactionsRepository(db, "pedro_prod")
    service = TransactionsService(repo, CategoriesService(CategoriesRepository(db, "pedro_prod")), "pedro_prod")
    doc = _run(
        service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=45000,
                category="food",
                date=datetime(2026, 6, 1, 12, 0),
                raw_text="spent 45k on pizza",
                confidence=0.92,
                idempotency_key="tx-abc-1",
            )
        )
    )
    assert doc["categoryId"] == "food"
    assert doc["amount"] == 45000
    assert doc["type"] == "expense"
    mirror = db.docs[(COLLECTION_EXPENSES, doc["$id"])]
    assert mirror["amount"] == 45000
    assert mirror["type"] == "expense"
    assert _audit_count(db, "transaction") == 1


def test_income_add_mirrors_into_income_collection() -> None:
    db = StubDatabases()
    _seed_categories(db)
    repo = TransactionsRepository(db, "pedro_prod")
    service = TransactionsService(repo, CategoriesService(CategoriesRepository(db, "pedro_prod")), "pedro_prod")
    doc = _run(
        service.add(
            TransactionCreate(
                type=TransactionType.INCOME,
                amount=1_200_000,
                category="salary",
                date=datetime(2026, 6, 1, 12, 0),
                raw_text="got paid 1.2m salary",
                confidence=0.98,
            )
        )
    )
    mirror = db.docs[(COLLECTION_INCOME, doc["$id"])]
    assert mirror["amount"] == 1_200_000
    assert mirror["type"] == "income"


def test_transactions_add_idempotency_uses_key_as_doc_id() -> None:
    db = StubDatabases()
    _seed_categories(db)
    repo = TransactionsRepository(db, "pedro_prod")
    service = TransactionsService(repo, CategoriesService(CategoriesRepository(db, "pedro_prod")), "pedro_prod")
    payload = TransactionCreate(
        type=TransactionType.EXPENSE,
        amount=1000,
        category="food",
        date=datetime(2026, 6, 1),
        idempotency_key="dup-key",
    )
    a = _run(service.add(payload))
    b = _run(service.add(payload))
    assert a["$id"] == b["$id"]
    assert _audit_count(db, "transaction") == 2


def test_transactions_update_changes_only_supplied() -> None:
    db = StubDatabases()
    _seed_categories(db)
    repo = TransactionsRepository(db, "pedro_prod")
    service = TransactionsService(repo, CategoriesService(CategoriesRepository(db, "pedro_prod")), "pedro_prod")
    doc = _run(
        service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=45000,
                category="food",
                date=datetime(2026, 6, 1),
            )
        )
    )
    updated = _run(
        service.update(doc["$id"], TransactionUpdate(amount=50000, notes="dinner"))
    )
    assert updated["amount"] == 50000
    assert updated["notes"] == "dinner"
    assert updated["type"] == "expense"
    mirror = db.docs[(COLLECTION_EXPENSES, doc["$id"])]
    assert mirror["amount"] == 50000
    assert mirror["notes"] == "dinner"
    assert _audit_count(db, "transaction") == 2


def test_transactions_update_type_moves_between_mirror_collections() -> None:
    db = StubDatabases()
    _seed_categories(db)
    repo = TransactionsRepository(db, "pedro_prod")
    service = TransactionsService(repo, CategoriesService(CategoriesRepository(db, "pedro_prod")), "pedro_prod")
    doc = _run(
        service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=45000,
                category="food",
                date=datetime(2026, 6, 1),
            )
        )
    )
    updated = _run(
        service.update(doc["$id"], TransactionUpdate(type=TransactionType.INCOME, category="salary"))
    )
    assert updated["type"] == "income"
    assert (COLLECTION_EXPENSES, doc["$id"]) not in db.docs
    assert (COLLECTION_INCOME, doc["$id"]) in db.docs


def test_transactions_delete_writes_audit() -> None:
    db = StubDatabases()
    _seed_categories(db)
    repo = TransactionsRepository(db, "pedro_prod")
    service = TransactionsService(repo, CategoriesService(CategoriesRepository(db, "pedro_prod")), "pedro_prod")
    doc = _run(
        service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=1000,
                category="food",
                date=datetime(2026, 6, 1),
            )
        )
    )
    _run(service.delete(doc["$id"]))
    assert (COLLECTION_TRANSACTIONS, doc["$id"]) not in db.docs
    assert (COLLECTION_EXPENSES, doc["$id"]) not in db.docs
    assert _audit_count(db, "transaction") == 2


def test_goals_delete_writes_audit() -> None:
    db = StubDatabases()
    repo = GoalsRepository(db, "pedro_prod")
    service = GoalsService(repo, "pedro_prod")
    doc = _run(
        service.create(
            GoalCreate(name="Macbook", target_amount=2_000_000)
        )
    )
    deleted = _run(service.delete(doc["$id"]))
    assert deleted["name"] == "Macbook"
    assert (COLLECTION_GOALS, doc["$id"]) not in db.docs
    assert _audit_count(db, "goal") == 2


def test_period_summary_day_and_month() -> None:
    db = StubDatabases()
    _seed_categories(db)
    tx_repo = TransactionsRepository(db, "pedro_prod")
    budget_repo = BudgetsRepository(db, "pedro_prod")
    goal_repo = GoalsRepository(db, "pedro_prod")
    categories = CategoriesService(CategoriesRepository(db, "pedro_prod"))
    tx_service = TransactionsService(tx_repo, categories, "pedro_prod")
    budgets = BudgetsService(budget_repo, tx_repo, categories, "pedro_prod")
    goals = GoalsService(goal_repo, "pedro_prod")
    _run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=30000,
                category="food",
                date=datetime(2026, 6, 3, 12, 0),
            )
        )
    )
    _run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.INCOME,
                amount=200000,
                category="salary",
                date=datetime(2026, 6, 1, 9, 0),
            )
        )
    )
    day = _run(period_summary(tx_repo, budgets, goals, period="day", today=date(2026, 6, 3)))
    month = _run(period_summary(tx_repo, budgets, goals, period="month", today=date(2026, 6, 3)))
    assert day["period"] == "day"
    assert day["transaction_count"] == 1
    assert day["total_spent"] == 30000
    assert month["period"] == "month"
    assert month["transaction_count"] == 2
    assert month["total_income"] == 200000


def test_budgets_get_status_math() -> None:
    db = StubDatabases()
    _seed_categories(db)
    tx_repo = TransactionsRepository(db, "pedro_prod")
    budget_repo = BudgetsRepository(db, "pedro_prod")
    categories = CategoriesService(CategoriesRepository(db, "pedro_prod"))
    service = BudgetsService(budget_repo, tx_repo, categories, "pedro_prod")

    budget = _run(
        service.create(
            BudgetCreate(
                name="June Food",
                category="food",
                amount=100000,
                period_start=date(2026, 6, 1),
                period_end=date(2026, 6, 30),
            )
        )
    )
    _run(
        TransactionsService(
            tx_repo, categories, "pedro_prod"
        ).add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=30000,
                category="food",
                date=datetime(2026, 6, 5),
            )
        )
    )
    _run(
        TransactionsService(
            tx_repo, categories, "pedro_prod"
        ).add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=20000,
                category="transport",
                date=datetime(2026, 6, 6),
            )
        )
    )
    _run(
        TransactionsService(
            tx_repo, categories, "pedro_prod"
        ).add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=10000,
                category="food",
                date=datetime(2026, 6, 25),
            )
        )
    )

    status = _run(service.get_status(budget["$id"]))
    assert status["spent"] == 40000
    assert status["remaining"] == 60000
    assert status["percent"] == 0.4
    assert status["warning"] is False
    assert status["hard_limit"] is False


def test_budget_status_warning_and_hard_limit() -> None:
    db = StubDatabases()
    _seed_categories(db)
    tx_repo = TransactionsRepository(db, "pedro_prod")
    budget_repo = BudgetsRepository(db, "pedro_prod")
    categories = CategoriesService(CategoriesRepository(db, "pedro_prod"))
    service = BudgetsService(budget_repo, tx_repo, categories, "pedro_prod")
    budget = _run(
        service.create(
            BudgetCreate(
                name="Tight",
                category="food",
                amount=100000,
                period_start=date(2026, 6, 1),
                period_end=date(2026, 6, 30),
                warning_threshold=0.5,
                hard_limit_threshold=0.9,
            )
        )
    )
    _run(
        TransactionsService(
            tx_repo, categories, "pedro_prod"
        ).add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=60000,
                category="food",
                date=datetime(2026, 6, 5),
            )
        )
    )
    warn = _run(service.get_status(budget["$id"]))
    assert warn["warning"] is True
    assert warn["hard_limit"] is False

    _run(
        TransactionsService(
            tx_repo, categories, "pedro_prod"
        ).add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=35000,
                category="food",
                date=datetime(2026, 6, 6),
            )
        )
    )
    hard = _run(service.get_status(budget["$id"]))
    assert hard["hard_limit"] is True
    assert hard["spent"] == 95000


def test_goals_get_status_required_daily() -> None:
    db = StubDatabases()
    repo = GoalsRepository(db, "pedro_prod")
    service = GoalsService(repo, "pedro_prod")
    today = date.today()
    deadline = today + timedelta(days=10)
    goal = _run(
        service.create(
            GoalCreate(
                name="MacBook",
                target_amount=300000,
                current_amount=100000,
                deadline=deadline,
            )
        )
    )
    status = _run(service.get_status(goal["$id"]))
    assert status["remaining"] == 200000
    assert status["days_left"] == 10
    assert status["required_daily"] == 20000
    assert status["completed"] is False


def test_goals_required_daily_ceiling_division() -> None:
    db = StubDatabases()
    repo = GoalsRepository(db, "pedro_prod")
    service = GoalsService(repo, "pedro_prod")
    today = date.today()
    deadline = today + timedelta(days=3)
    goal = _run(
        service.create(
            GoalCreate(
                name="Trip",
                target_amount=100,
                current_amount=0,
                deadline=deadline,
            )
        )
    )
    status = _run(service.get_status(goal["$id"]))
    assert status["required_daily"] == 34


def test_goals_completed_status() -> None:
    db = StubDatabases()
    repo = GoalsRepository(db, "pedro_prod")
    service = GoalsService(repo, "pedro_prod")
    today = date.today()
    deadline = today + timedelta(days=30)
    goal = _run(
        service.create(
            GoalCreate(
                name="Done",
                target_amount=1000,
                current_amount=1000,
                deadline=deadline,
            )
        )
    )
    status = _run(service.get_status(goal["$id"]))
    assert status["completed"] is True
    assert status["required_daily"] is None


def test_insights_detect_spending_anomalies() -> None:
    db = StubDatabases()
    _seed_categories(db)
    tx_repo = TransactionsRepository(db, "pedro_prod")
    service = TransactionsService(tx_repo, CategoriesService(CategoriesRepository(db, "pedro_prod")), "pedro_prod")
    today = date(2026, 6, 3)
    last_week_start = today - timedelta(days=7)
    last_week_end = today - timedelta(days=1)
    _run(
        service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=10000,
                category="food",
                date=datetime.combine(last_week_start, datetime.min.time()),
            )
        )
    )
    _run(
        service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=25000,
                category="food",
                date=datetime.combine(today, datetime.min.time()),
            )
        )
    )
    anomalies = _run(
        detect_spending_anomalies(tx_repo, threshold=0.5, today=today)
    )
    assert len(anomalies) == 1
    assert anomalies[0]["category"] == "food"
    assert anomalies[0]["delta_pct"] == 150.0


def test_reports_weekly_summary() -> None:
    db = StubDatabases()
    _seed_categories(db)
    tx_repo = TransactionsRepository(db, "pedro_prod")
    budget_repo = BudgetsRepository(db, "pedro_prod")
    goal_repo = GoalsRepository(db, "pedro_prod")
    categories = CategoriesService(CategoriesRepository(db, "pedro_prod"))
    tx_service = TransactionsService(tx_repo, categories, "pedro_prod")
    budget_service = BudgetsService(budget_repo, tx_repo, categories, "pedro_prod")
    goal_service = GoalsService(goal_repo, "pedro_prod")

    today = date(2026, 6, 3)
    _run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=50000,
                category="food",
                date=datetime.combine(today - timedelta(days=1), datetime.min.time()),
            )
        )
    )
    _run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.INCOME,
                amount=500000,
                category="salary",
                date=datetime.combine(today, datetime.min.time()),
            )
        )
    )
    _run(
        budget_service.create(
            BudgetCreate(
                name="Weekly Food",
                category="food",
                amount=200000,
                period_start=today - timedelta(days=today.weekday()),
                period_end=today + timedelta(days=6 - today.weekday()),
            )
        )
    )
    _run(
        goal_service.create(
            GoalCreate(
                name="MacBook",
                target_amount=3000000,
                current_amount=850000,
                deadline=today + timedelta(days=180),
            )
        )
    )

    summary = _run(
        weekly_summary(tx_repo, budget_service, goal_service, today=today)
    )
    assert summary["total_spent"] == 50000
    assert summary["total_income"] == 500000
    assert summary["net"] == 450000
    assert summary["top_categories"][0]["category"] == "food"
    assert len(summary["budgets"]) == 1
    assert len(summary["goals"]) == 1
    assert summary["budgets"][0]["spent"] == 50000
