import asyncio
import os
from datetime import date, datetime, timedelta

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

from pedro.app.appwrite.ids import (  # noqa: E402
    COLLECTION_ACCOUNTS,
    COLLECTION_AUDIT_LOGS,
    COLLECTION_BUDGETS,
    COLLECTION_CATEGORIES,
    COLLECTION_CORRECTION_RULES,
    COLLECTION_EXPENSES,
    COLLECTION_GOALS,
    COLLECTION_INCOME,
    COLLECTION_TRANSACTIONS,
)
from pedro.app.appwrite.repositories import (  # noqa: E402
    AccountsRepository,
    BudgetsRepository,
    CategoriesRepository,
    CorrectionRulesRepository,
    GoalsRepository,
    TransactionsRepository,
)
from pedro.app.finance.accounts import AccountsService  # noqa: E402
from pedro.app.finance.budgets import BudgetsService  # noqa: E402
from pedro.app.finance.categories import (  # noqa: E402
    CategoriesService,
    CategoryNotFoundError,
)
from pedro.app.finance.correction_rules import CorrectionRulesService  # noqa: E402
from pedro.app.finance.goals import GoalsService  # noqa: E402
from pedro.app.finance.insights import detect_spending_anomalies  # noqa: E402
from pedro.app.finance.reports import cashflow_forecast, compare_periods, period_summary, spending_anomalies, weekly_summary  # noqa: E402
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


def test_period_summary_last_three_days_includes_balance_and_daily_breakdown() -> None:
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
                type=TransactionType.INCOME,
                amount=500000,
                category="salary",
                date=datetime(2026, 5, 31, 9, 0),
            )
        )
    )
    _run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=10000,
                category="food",
                date=datetime(2026, 6, 1, 12, 0),
            )
        )
    )
    _run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.INCOME,
                amount=40000,
                category="salary",
                date=datetime(2026, 6, 2, 9, 0),
            )
        )
    )
    _run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=5000,
                category="transport",
                date=datetime(2026, 6, 3, 18, 0),
            )
        )
    )
    summary = _run(period_summary(tx_repo, budgets, goals, days=3, today=date(2026, 6, 3)))
    assert summary["period"] == "custom"
    assert summary["start"] == "2026-06-01"
    assert summary["end"] == "2026-06-03"
    assert summary["transaction_count"] == 3
    assert summary["total_spent"] == 15000
    assert summary["total_income"] == 40000
    assert summary["net"] == 25000
    assert summary["closing_balance"] == 525000
    assert summary["daily_breakdown"] == [
        {
            "date": "2026-06-01",
            "transaction_count": 1,
            "total_spent": 10000,
            "total_income": 0,
            "net": -10000,
        },
        {
            "date": "2026-06-02",
            "transaction_count": 1,
            "total_spent": 0,
            "total_income": 40000,
            "net": 40000,
        },
        {
            "date": "2026-06-03",
            "transaction_count": 1,
            "total_spent": 5000,
            "total_income": 0,
            "net": -5000,
        },
    ]


def test_transactions_find_filters_by_amount_and_category() -> None:
    db = StubDatabases()
    _seed_categories(db)
    repo = TransactionsRepository(db, "pedro_prod")
    categories = CategoriesService(CategoriesRepository(db, "pedro_prod"))
    service = TransactionsService(repo, categories, "pedro_prod")
    _run(
        service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=15000,
                category="food",
                date=datetime(2026, 6, 2, 12, 0),
            )
        )
    )
    _run(
        service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=15000,
                category="transport",
                date=datetime(2026, 6, 2, 18, 0),
            )
        )
    )
    matches = _run(service.find(amount=15000, category="food", limit=5))
    assert len(matches) == 1
    assert matches[0]["categoryId"] == "food"


def test_compare_periods_last_three_days() -> None:
    db = StubDatabases()
    _seed_categories(db)
    tx_repo = TransactionsRepository(db, "pedro_prod")
    budget_repo = BudgetsRepository(db, "pedro_prod")
    goal_repo = GoalsRepository(db, "pedro_prod")
    categories = CategoriesService(CategoriesRepository(db, "pedro_prod"))
    service = TransactionsService(tx_repo, categories, "pedro_prod")
    budgets = BudgetsService(budget_repo, tx_repo, categories, "pedro_prod")
    goals = GoalsService(goal_repo, "pedro_prod")
    for dt, amount, tx_type, category in [
        (datetime(2026, 5, 29, 12, 0), 10000, TransactionType.EXPENSE, "food"),
        (datetime(2026, 5, 30, 12, 0), 20000, TransactionType.INCOME, "salary"),
        (datetime(2026, 5, 31, 12, 0), 5000, TransactionType.EXPENSE, "transport"),
        (datetime(2026, 6, 1, 12, 0), 15000, TransactionType.EXPENSE, "food"),
        (datetime(2026, 6, 2, 12, 0), 30000, TransactionType.INCOME, "salary"),
        (datetime(2026, 6, 3, 12, 0), 5000, TransactionType.EXPENSE, "transport"),
    ]:
        _run(
            service.add(
                TransactionCreate(
                    type=tx_type,
                    amount=amount,
                    category=category,
                    date=dt,
                )
            )
        )
    result = _run(compare_periods(tx_repo, budgets, goals, days=3, today=date(2026, 6, 3)))
    assert result["current"]["net"] == 10000
    assert result["previous"]["net"] == 5000
    assert result["delta_net"] == 5000


def test_reports_spending_anomalies_detects_jump() -> None:
    db = StubDatabases()
    _seed_categories(db)
    tx_repo = TransactionsRepository(db, "pedro_prod")
    budget_repo = BudgetsRepository(db, "pedro_prod")
    goal_repo = GoalsRepository(db, "pedro_prod")
    categories = CategoriesService(CategoriesRepository(db, "pedro_prod"))
    service = TransactionsService(tx_repo, categories, "pedro_prod")
    budgets = BudgetsService(budget_repo, tx_repo, categories, "pedro_prod")
    goals = GoalsService(goal_repo, "pedro_prod")
    for day in range(1, 6):
        _run(
            service.add(
                TransactionCreate(
                    type=TransactionType.EXPENSE,
                    amount=10000,
                    category="food",
                    date=datetime(2026, 5, day, 12, 0),
                )
            )
        )
    _run(
        service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=30000,
                category="food",
                date=datetime(2026, 6, 3, 12, 0),
            )
        )
    )
    result = _run(spending_anomalies(tx_repo, budgets, goals, days=1, lookback_days=30, today=date(2026, 6, 3)))
    assert len(result["items"]) == 1
    assert result["items"][0]["baseline_amount"] == 10000


def test_account_balances_use_opening_balance_and_transactions() -> None:
    db = StubDatabases()
    _seed_categories(db)
    tx_repo = TransactionsRepository(db, "pedro_prod")
    account_repo = AccountsRepository(db, "pedro_prod")
    categories = CategoriesService(CategoriesRepository(db, "pedro_prod"))
    accounts = AccountsService(account_repo, tx_repo, "pedro_prod")
    tx_service = TransactionsService(tx_repo, categories, "pedro_prod", accounts_service=accounts)
    account = _run(
        accounts.create(
            name="M-Pesa",
            account_type="mobile_money",
            opening_balance=100000,
            is_default=True,
        )
    )
    _run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=15000,
                account_id=account["$id"],
                category="food",
                date=datetime(2026, 6, 3, 12, 0),
            )
        )
    )
    balances = _run(accounts.balances())
    assert balances["total_balance"] == 85000
    assert balances["accounts"][0]["balance"] == 85000


def test_account_reconcile_adjusts_opening_balance() -> None:
    db = StubDatabases()
    _seed_categories(db)
    tx_repo = TransactionsRepository(db, "pedro_prod")
    account_repo = AccountsRepository(db, "pedro_prod")
    categories = CategoriesService(CategoriesRepository(db, "pedro_prod"))
    accounts = AccountsService(account_repo, tx_repo, "pedro_prod")
    tx_service = TransactionsService(tx_repo, categories, "pedro_prod", accounts_service=accounts)
    account = _run(
        accounts.create(
            name="Cash",
            account_type="cash",
            opening_balance=100000,
            is_default=True,
        )
    )
    _run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=20000,
                account_id=account["$id"],
                category="food",
                date=datetime(2026, 6, 3, 12, 0),
            )
        )
    )
    result = _run(accounts.reconcile(account_id=account["$id"], actual_balance=90000))
    assert result["delta"] == 10000
    balances = _run(accounts.balances())
    assert balances["accounts"][0]["balance"] == 90000


def test_correction_rule_learns_merchant_category() -> None:
    db = StubDatabases()
    _seed_categories(db)
    tx_repo = TransactionsRepository(db, "pedro_prod")
    account_repo = AccountsRepository(db, "pedro_prod")
    rule_repo = CorrectionRulesRepository(db, "pedro_prod")
    categories = CategoriesService(CategoriesRepository(db, "pedro_prod"))
    accounts = AccountsService(account_repo, tx_repo, "pedro_prod")
    rules = CorrectionRulesService(rule_repo)
    service = TransactionsService(
        tx_repo,
        categories,
        "pedro_prod",
        accounts_service=accounts,
        correction_rules_service=rules,
    )
    tx = _run(
        service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=12000,
                category="food",
                merchant="Bolt",
                date=datetime(2026, 6, 3, 12, 0),
            )
        )
    )
    _run(service.update(tx["$id"], TransactionUpdate(category="transport")))
    learned = _run(rules.match("Bolt", tx_type="expense"))
    assert learned["categoryId"] == "transport"
    next_tx = _run(
        service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=15000,
                category="food",
                merchant="Bolt",
                date=datetime(2026, 6, 4, 12, 0),
            )
        )
    )
    assert next_tx["categoryId"] == "transport"


def test_cashflow_forecast_projects_end_balance() -> None:
    db = StubDatabases()
    _seed_categories(db)
    tx_repo = TransactionsRepository(db, "pedro_prod")
    budget_repo = BudgetsRepository(db, "pedro_prod")
    goal_repo = GoalsRepository(db, "pedro_prod")
    categories = CategoriesService(CategoriesRepository(db, "pedro_prod"))
    service = TransactionsService(tx_repo, categories, "pedro_prod")
    budgets = BudgetsService(budget_repo, tx_repo, categories, "pedro_prod")
    goals = GoalsService(goal_repo, "pedro_prod")
    _run(
        service.add(
            TransactionCreate(
                type=TransactionType.INCOME,
                amount=300000,
                category="salary",
                date=datetime(2026, 6, 1, 9, 0),
            )
        )
    )
    for day in range(1, 6):
        _run(
            service.add(
                TransactionCreate(
                    type=TransactionType.EXPENSE,
                    amount=10000,
                    category="food",
                    date=datetime(2026, 6, day, 12, 0),
                )
            )
        )
    forecast = _run(
        cashflow_forecast(tx_repo, budgets, goals, days=10, today=date(2026, 6, 5))
    )
    assert forecast["start_balance"] == 250000
    assert forecast["projected_expenses"] > 0
    assert forecast["projected_end_balance"] < forecast["start_balance"]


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
