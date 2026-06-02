import asyncio
import os
from datetime import date, datetime

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

from pedro.app.agent.context import (
    AgentContext,
    ContextLoader,
    EventLogger,
    Memory,
)
from pedro.app.agent.intent_classifier import IntentClassifier
from pedro.app.agent.intents import Intent
from pedro.app.agent.orchestrator import Orchestrator
from pedro.app.agent.tools import build_default_registry
from pedro.app.agent.response import (
    format_add_transaction,
    format_budget_status,
    format_goal_status,
    format_weekly_summary,
)
from pedro.app.appwrite.ids import (
    COLLECTION_BUDGETS,
    COLLECTION_CATEGORIES,
    COLLECTION_CONVERSATION_EVENTS,
    COLLECTION_GOALS,
    COLLECTION_MEMORIES,
    COLLECTION_OWNER_PROFILE,
    COLLECTION_SETTINGS,
    COLLECTION_TRANSACTIONS,
)
from pedro.app.appwrite.repositories import (
    BudgetsRepository,
    CategoriesRepository,
    ConversationEventsRepository,
    GoalsRepository,
    MemoriesRepository,
    OwnerProfileRepository,
    SettingsRepository,
    TransactionsRepository,
)
from pedro.app.finance.budgets import BudgetsService
from pedro.app.finance.categories import CategoriesService
from pedro.app.finance.goals import GoalsService
from pedro.app.finance.reports import period_summary, weekly_summary
from pedro.app.finance.schemas import (
    BudgetCreate,
    GoalCreate,
    TransactionCreate,
    TransactionType,
)
from pedro.app.finance.transactions import TransactionsService
from pedro.app.tests.stubs import StubDatabases


def _seed(db: StubDatabases) -> None:
    asyncio.run(_seed_async(db))


async def _seed_async(db: StubDatabases) -> None:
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


def _wire(db: StubDatabases):
    cats = CategoriesService(CategoriesRepository(db, "pedro_prod"))
    tx_repo = TransactionsRepository(db, "pedro_prod")
    budget_repo = BudgetsRepository(db, "pedro_prod")
    goal_repo = GoalsRepository(db, "pedro_prod")
    settings_repo = SettingsRepository(db, "pedro_prod")
    tx_service = TransactionsService(tx_repo, cats, "pedro_prod")
    budget_service = BudgetsService(budget_repo, tx_repo, cats, "pedro_prod")
    goal_service = GoalsService(goal_repo, "pedro_prod")
    report = _ReportProxy(tx_repo, budget_service, goal_service)
    return tx_service, budget_service, goal_service, settings_repo, report, cats


class _ReportProxy:
    def __init__(self, tx_repo, budget_service, goal_service) -> None:
        self._tx = tx_repo
        self._b = budget_service
        self._g = goal_service

    async def weekly_summary(self) -> dict:
        return await weekly_summary(self._tx, self._b, self._g)

    async def period_summary(self, *, period: str) -> dict:
        return await period_summary(self._tx, self._b, self._g, period=period)


def _orchestrator(db: StubDatabases, today: date | None = None) -> Orchestrator:
    _seed(db)
    tx_service, budget_service, goal_service, settings_repo, report, cats = _wire(db)

    owner_repo = OwnerProfileRepository(db, "pedro_prod")
    settings_repo_default = settings_repo
    memories_repo = MemoriesRepository(db, "pedro_prod")
    events_repo = ConversationEventsRepository(db, "pedro_prod")

    context_loader = ContextLoader(
        owner_repo=owner_repo,
        settings_repo=settings_repo_default,
        budgets_service=budget_service,
        goals_service=goal_service,
        memories_repo=memories_repo,
    )
    memory = Memory(memories_repo)
    event_logger = EventLogger(events_repo)

    registry = build_default_registry(
        transactions_service=tx_service,
        budgets_service=budget_service,
        goals_service=goal_service,
        settings_service=settings_repo_default,
        report_service=report,
    )
    return Orchestrator(
        context_loader=context_loader,
        classifier=IntentClassifier(),
        tools=registry,
        memory=memory,
        event_logger=event_logger,
        transactions_service=tx_service,
        goals_service=goal_service,
    )


def test_add_transaction_flow() -> None:
    db = StubDatabases()
    orch = _orchestrator(db)
    response = asyncio.run(orch.handle("I spent 45k on pizza"))
    assert response.intent == Intent.ADD_TRANSACTION
    assert "45,000" in response.text
    assert "food" in response.text.lower()
    assert len(response.tool_calls) == 1
    assert response.tool_calls[0]["name"] == "add_transaction"
    tx_docs = [d for (c, _), d in db.docs.items() if c == COLLECTION_TRANSACTIONS]
    assert len(tx_docs) == 1
    assert tx_docs[0]["amount"] == 45000


def test_ask_budget_with_no_budgets() -> None:
    db = StubDatabases()
    orch = _orchestrator(db)
    response = asyncio.run(orch.handle("how is my food budget?"))
    assert response.intent == Intent.ASK_BUDGET
    assert "No active budgets" in response.text


def test_ask_budget_with_active_budget() -> None:
    db = StubDatabases()
    _seed(db)
    _, budget_service, _, _, _, cats = _wire(db)
    asyncio.run(
        budget_service.create(
            BudgetCreate(
                name="June Food",
                category="food",
                amount=100000,
                period_start=date(2026, 6, 1),
                period_end=date(2026, 6, 30),
            )
        )
    )
    orch = _orchestrator(db)
    response = asyncio.run(orch.handle("how is my food budget?"))
    assert response.intent == Intent.ASK_BUDGET
    assert "June Food" in response.text
    assert "100,000" in response.text


def test_goal_status() -> None:
    db = StubDatabases()
    _seed(db)
    _, _, goal_service, _, _, _ = _wire(db)
    asyncio.run(
        goal_service.create(
            GoalCreate(
                name="MacBook",
                target_amount=3000000,
                current_amount=1000000,
                deadline=date(2027, 1, 1),
            )
        )
    )
    orch = _orchestrator(db)
    response = asyncio.run(orch.handle("how is my macbook goal?"))
    assert response.intent == Intent.GOAL_STATUS
    assert "MacBook" in response.text


def test_weekly_review() -> None:
    db = StubDatabases()
    orch = _orchestrator(db)
    response = asyncio.run(orch.handle("weekly summary please"))
    assert response.intent == Intent.WEEKLY_REVIEW
    assert "Week of" in response.text


def test_create_goal() -> None:
    db = StubDatabases()
    orch = _orchestrator(db)
    response = asyncio.run(orch.handle("I want to save 3m for a MacBook by 2027-01-01"))
    assert response.intent == Intent.CREATE_GOAL
    assert "MacBook" in response.text
    goal_docs = [d for (c, _), d in db.docs.items() if c == COLLECTION_GOALS]
    assert len(goal_docs) == 1


def test_update_settings_lower_roast() -> None:
    db = StubDatabases()
    _seed(db)
    _, _, _, settings_repo, _, _ = _wire(db)
    asyncio.run(settings_repo.upsert_default({"roastLevel": 5}))
    orch = _orchestrator(db)
    response = asyncio.run(orch.handle("lower the roast to 2"))
    assert response.intent == Intent.UPDATE_SETTINGS
    assert any(
        d.get("roastLevel") == 2
        for (c, _), d in db.docs.items()
        if c == COLLECTION_SETTINGS
    )


def test_bro_chat() -> None:
    db = StubDatabases()
    orch = _orchestrator(db)
    response = asyncio.run(orch.handle("hello there"))
    assert response.intent == Intent.BESTIE_CHAT
    assert "spend" in response.text.lower() or "budget" in response.text.lower()


def test_add_transaction_missing_amount_asks_followup() -> None:
    db = StubDatabases()
    orch = _orchestrator(db)
    response = asyncio.run(orch.handle("I bought lunch"))
    assert response.intent == Intent.ADD_TRANSACTION
    assert "need the amount" in response.text.lower()
    tx_docs = [d for (c, _), d in db.docs.items() if c == COLLECTION_TRANSACTIONS]
    assert tx_docs == []


def test_period_summary_day() -> None:
    db = StubDatabases()
    orch = _orchestrator(db)
    _, _, _, _, _, cats = _wire(db)
    tx_service = TransactionsService(TransactionsRepository(db, "pedro_prod"), cats, "pedro_prod")
    asyncio.run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=15000,
                category="food",
                date=datetime(2026, 6, 1, 12, 0),
            )
        )
    )
    response = asyncio.run(orch.handle("give me today's transaction summary"))
    assert response.intent == Intent.PERIOD_SUMMARY
    assert "transactions" in response.text.lower()


def test_delete_last_transaction_requires_confirmation_then_deletes() -> None:
    db = StubDatabases()
    orch = _orchestrator(db)
    _, _, _, _, _, cats = _wire(db)
    tx_service = TransactionsService(TransactionsRepository(db, "pedro_prod"), cats, "pedro_prod")
    doc = asyncio.run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=12000,
                category="food",
                date=datetime(2026, 6, 1, 12, 0),
            )
        )
    )
    prompt = asyncio.run(orch.handle("delete my last transaction"))
    assert prompt.intent == Intent.DELETE_TRANSACTION
    assert "reply 'yes'" in prompt.text.lower()
    confirmed = asyncio.run(orch.handle("yes"))
    assert confirmed.intent == Intent.DELETE_TRANSACTION
    assert "deleted transaction" in confirmed.text.lower()
    assert (COLLECTION_TRANSACTIONS, doc["$id"]) not in db.docs


def test_delete_goal_can_be_cancelled() -> None:
    db = StubDatabases()
    orch = _orchestrator(db)
    _, _, goal_service, _, _, _ = _wire(db)
    goal = asyncio.run(goal_service.create(GoalCreate(name="Macbook", target_amount=2_000_000)))
    prompt = asyncio.run(orch.handle("delete goal Macbook"))
    assert prompt.intent == Intent.DELETE_GOAL
    cancelled = asyncio.run(orch.handle("no"))
    assert "canceled" in cancelled.text.lower()
    assert (COLLECTION_GOALS, goal["$id"]) in db.docs


def test_event_logged() -> None:
    db = StubDatabases()
    orch = _orchestrator(db)
    asyncio.run(orch.handle("I spent 10k on lunch"))
    events = [d for (c, _), d in db.docs.items() if c == COLLECTION_CONVERSATION_EVENTS]
    assert len(events) == 1
    assert events[0]["intent"] == "add_transaction"


def test_event_logged_with_update_id() -> None:
    db = StubDatabases()
    orch = _orchestrator(db)
    asyncio.run(orch.handle("I spent 10k on lunch", update_id="u-99"))
    events = [d for (c, _), d in db.docs.items() if c == COLLECTION_CONVERSATION_EVENTS]
    assert len(events) == 1
    assert events[0]["updateId"] == "u-99"


def test_unknown_empty_text() -> None:
    db = StubDatabases()
    orch = _orchestrator(db)
    response = asyncio.run(orch.handle(""))
    assert response.intent == Intent.UNKNOWN
    assert response.text == ""


def test_format_helpers() -> None:
    assert "Logged: 45,000" in format_add_transaction(
        {"amount": 45000, "currency": "TZS", "categoryId": "food", "confidence": 0.95}
    )
    assert "No active budgets" in format_budget_status({"statuses": []})
    assert "No active goals" in format_goal_status({"statuses": []})
    assert "Week of" in format_weekly_summary(
        {"week_start": "2026-06-01", "total_spent": 0, "total_income": 0, "net": 0, "top_categories": []}
    )


def test_format_budget_warning_marker() -> None:
    s = format_budget_status(
        {
            "statuses": [
                {
                    "budget": {"name": "Food", "amount": 1000, "currency": "TZS"},
                    "spent": 800,
                    "percent": 0.8,
                    "warning": True,
                    "hard_limit": False,
                }
            ]
        }
    )
    assert "heads up" in s.lower()
