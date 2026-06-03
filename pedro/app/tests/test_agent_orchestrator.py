import asyncio
import json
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
from pedro.app.agent.llm import StubLLM
from pedro.app.agent.orchestrator import Orchestrator
from pedro.app.agent.tool_router import ToolRouter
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
    COLLECTION_RECURRING_PAYMENTS,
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
    RecurringPaymentsRepository,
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
    RecurringPaymentCreate,
    RecurringPaymentFrequency,
    RecurringPaymentMarkPaid,
    RecurringPaymentUpdate,
    TransactionCreate,
    TransactionType,
)
from pedro.app.finance.transactions import TransactionsService
from pedro.app.finance.recurring_payments import RecurringPaymentsService
from pedro.app.tests.stubs import StubDatabases


def _seed(db: StubDatabases) -> None:
    asyncio.run(_seed_async(db))


async def _seed_async(db: StubDatabases) -> None:
    for slug, label, kind in [
        ("food", "Food", "expense"),
        ("transport", "Transport", "expense"),
        ("salary", "Salary", "income"),
        ("rent", "Rent", "expense"),
        ("entertainment", "Entertainment", "expense"),
        ("health", "Health", "expense"),
        ("other_expense", "Other", "expense"),
        ("other_income", "Other Income", "income"),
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
    rp_repo = RecurringPaymentsRepository(db, "pedro_prod")
    settings_repo = SettingsRepository(db, "pedro_prod")
    tx_service = TransactionsService(tx_repo, cats, "pedro_prod")
    budget_service = BudgetsService(budget_repo, tx_repo, cats, "pedro_prod")
    goal_service = GoalsService(goal_repo, "pedro_prod")
    rp_service = RecurringPaymentsService(rp_repo, tx_repo, cats, "pedro_prod")
    report = _ReportProxy(tx_repo, budget_service, goal_service)
    return tx_service, budget_service, goal_service, rp_service, settings_repo, report, cats


class _ReportProxy:
    def __init__(self, tx_repo, budget_service, goal_service) -> None:
        self._tx = tx_repo
        self._b = budget_service
        self._g = goal_service

    async def weekly_summary(self) -> dict:
        return await weekly_summary(self._tx, self._b, self._g)

    async def period_summary(self, *, period: str) -> dict:
        return await period_summary(self._tx, self._b, self._g, period=period)


def _orchestrator(
    db: StubDatabases,
    scripted_llm: list[str] | None = None,
    today: date | None = None,
) -> tuple[Orchestrator, StubLLM]:
    """Build an orchestrator whose LLM is fully scripted for deterministic tests.

    ``scripted_llm`` is consumed in order: odd calls are router decisions,
    even calls (when a tool ran) are reply generation. If unset, the router
    falls back to no-tool and the reply LLM is never called.
    """
    _seed(db)
    tx_service, budget_service, goal_service, rp_service, settings_repo, report, cats = _wire(db)

    owner_repo = OwnerProfileRepository(db, "pedro_prod")
    memories_repo = MemoriesRepository(db, "pedro_prod")
    events_repo = ConversationEventsRepository(db, "pedro_prod")

    context_loader = ContextLoader(
        owner_repo=owner_repo,
        settings_repo=settings_repo,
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
        settings_service=settings_repo,
        report_service=report,
        recurring_payments_service=rp_service,
    )
    llm = StubLLM(scripted=list(scripted_llm or []))
    router = ToolRouter(llm, registry, live_data_provider=None)
    orch = Orchestrator(
        context_loader=context_loader,
        tools=registry,
        memory=memory,
        event_logger=event_logger,
        router=router,
        llm=llm,
    )
    return orch, llm


def _router_pick(tool: str, args: dict | None = None, *, reason: str = "test") -> str:
    payload = {"tool": tool, "args": args or {}, "reason": reason}
    return json.dumps(payload)


def _router_no_tool(reply: str = "yo") -> str:
    return json.dumps({"tool": None, "reply": reply, "reason": "just chat"})


def test_add_transaction_flow() -> None:
    db = StubDatabases()
    today_iso = datetime.utcnow().isoformat()
    orch, _ = _orchestrator(
        db,
        scripted_llm=[
            _router_pick(
                "add_transaction",
                {
                    "type": "expense",
                    "amount": 45000,
                    "category": "food",
                    "currency": "TZS",
                    "date": today_iso,
                    "merchant": "Pizza Place",
                    "confidence": 0.95,
                },
            ),
            "Logged it bro. 45k on food.",
        ],
    )
    response = asyncio.run(orch.handle("I spent 45k on pizza"))
    assert response.intent.value == "add_transaction"
    assert "45,000" in response.text or "45k" in response.text
    assert "food" in response.text.lower()
    assert len(response.tool_calls) == 1
    assert response.tool_calls[0]["name"] == "add_transaction"
    tx_docs = [d for (c, _), d in db.docs.items() if c == COLLECTION_TRANSACTIONS]
    assert len(tx_docs) == 1
    assert tx_docs[0]["amount"] == 45000


def test_add_income_flow() -> None:
    db = StubDatabases()
    today_iso = datetime.utcnow().isoformat()
    orch, _ = _orchestrator(
        db,
        scripted_llm=[
            _router_pick(
                "add_transaction",
                {
                    "type": "income",
                    "amount": 200000,
                    "category": "salary",
                    "currency": "TZS",
                    "date": today_iso,
                    "confidence": 0.95,
                },
            ),
            "Got it bro. 200k salary logged.",
        ],
    )
    response = asyncio.run(orch.handle("i got paid 200k salary"))
    assert response.intent.value == "add_transaction"
    assert "200,000" in response.text or "200k" in response.text
    tx_docs = [d for (c, _), d in db.docs.items() if c == COLLECTION_TRANSACTIONS]
    assert len(tx_docs) == 1
    assert tx_docs[0]["type"] == "income"
    assert tx_docs[0]["amount"] == 200000


def test_ask_budget_with_no_budgets() -> None:
    db = StubDatabases()
    orch, _ = _orchestrator(
        db,
        scripted_llm=[
            _router_pick("get_budget_status", {"category": "food"}),
            "No active budgets yet.",
        ],
    )
    response = asyncio.run(orch.handle("how is my food budget?"))
    assert response.intent.value == "ask_budget"
    assert "No active budgets" in response.text


def test_ask_budget_with_active_budget() -> None:
    db = StubDatabases()
    _seed(db)
    _, budget_service, _, _, _, _, _ = _wire(db)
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
    orch, _ = _orchestrator(
        db,
        scripted_llm=[
            _router_pick("get_budget_status", {"category": "food"}),
            "June Food: 0/100,000 (0%).",
        ],
    )
    response = asyncio.run(orch.handle("how is my food budget?"))
    assert response.intent.value == "ask_budget"
    assert "June Food" in response.text
    assert "100,000" in response.text


def test_goal_status() -> None:
    db = StubDatabases()
    _seed(db)
    _, _, goal_service, _, _, _, _ = _wire(db)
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
    orch, _ = _orchestrator(
        db,
        scripted_llm=[
            _router_pick("get_goal_status", {"name": "MacBook"}),
            "MacBook: 1,000,000/3,000,000 (33%).",
        ],
    )
    response = asyncio.run(orch.handle("how is my macbook goal?"))
    assert response.intent.value == "goal_status"
    assert "MacBook" in response.text


def test_weekly_review() -> None:
    db = StubDatabases()
    orch, _ = _orchestrator(
        db,
        scripted_llm=[
            _router_pick("get_weekly_summary", {}),
            "Week of 2026-06-01: spent 0, income 0, net 0.",
        ],
    )
    response = asyncio.run(orch.handle("weekly summary please"))
    assert response.intent.value == "weekly_review"
    assert "Week of" in response.text


def test_create_goal() -> None:
    db = StubDatabases()
    orch, _ = _orchestrator(
        db,
        scripted_llm=[
            _router_pick(
                "create_goal",
                {
                    "name": "MacBook",
                    "target_amount": 3000000,
                    "currency": "TZS",
                    "deadline": "2027-01-01T00:00:00",
                    "priority": "medium",
                },
            ),
            "Created goal: MacBook target 3,000,000 TZS.",
        ],
    )
    response = asyncio.run(orch.handle("I want to save 3m for a MacBook by 2027-01-01"))
    assert response.intent.value == "create_goal"
    assert "MacBook" in response.text
    goal_docs = [d for (c, _), d in db.docs.items() if c == COLLECTION_GOALS]
    assert len(goal_docs) == 1
    assert goal_docs[0]["targetAmount"] == 3000000


def test_update_settings_lower_roast() -> None:
    db = StubDatabases()
    _seed(db)
    _, _, _, _, settings_repo, _, _ = _wire(db)
    asyncio.run(settings_repo.upsert_default({"roastLevel": 5}))
    orch, _ = _orchestrator(
        db,
        scripted_llm=[
            _router_pick("update_settings", {"roast_level": 2}),
            "Settings updated.",
        ],
    )
    response = asyncio.run(orch.handle("lower the roast to 2"))
    assert response.intent.value == "update_settings"
    assert any(
        d.get("roastLevel") == 2
        for (c, _), d in db.docs.items()
        if c == COLLECTION_SETTINGS
    )


def test_bro_chat_when_no_tool_needed() -> None:
    db = StubDatabases()
    orch, _ = _orchestrator(
        db,
        scripted_llm=[
            _router_no_tool("Yo bro, how can I help?"),
            "Yo bro, how can I help?",
        ],
    )
    response = asyncio.run(orch.handle("hello there"))
    assert response.intent.value == "bestie_chat"
    assert response.text == "Yo bro, how can I help?"
    assert len(response.tool_calls) == 0


def test_period_summary_day() -> None:
    db = StubDatabases()
    orch, _ = _orchestrator(
        db,
        scripted_llm=[
            _router_pick("get_period_summary", {"period": "day"}),
            "Today: 1 transactions, spent 15,000, income 0, net -15,000.",
        ],
    )
    _, _, _, _, _, _, cats = _wire(db)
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
    assert response.intent.value == "period_summary"
    assert "transactions" in response.text.lower()


def test_event_logged() -> None:
    db = StubDatabases()
    today_iso = datetime.utcnow().isoformat()
    orch, _ = _orchestrator(
        db,
        scripted_llm=[
            _router_pick(
                "add_transaction",
                {
                    "type": "expense",
                    "amount": 10000,
                    "category": "food",
                    "currency": "TZS",
                    "date": today_iso,
                    "confidence": 0.95,
                },
            ),
            "ok",
        ],
    )
    asyncio.run(orch.handle("I spent 10k on lunch"))
    events = [d for (c, _), d in db.docs.items() if c == COLLECTION_CONVERSATION_EVENTS]
    assert len(events) == 1
    assert events[0]["intent"] == "add_transaction"


def test_event_logged_with_update_id() -> None:
    db = StubDatabases()
    today_iso = datetime.utcnow().isoformat()
    orch, _ = _orchestrator(
        db,
        scripted_llm=[
            _router_pick(
                "add_transaction",
                {
                    "type": "expense",
                    "amount": 10000,
                    "category": "food",
                    "currency": "TZS",
                    "date": today_iso,
                    "confidence": 0.95,
                },
            ),
            "ok",
        ],
    )
    asyncio.run(orch.handle("I spent 10k on lunch", update_id="u-99"))
    events = [d for (c, _), d in db.docs.items() if c == COLLECTION_CONVERSATION_EVENTS]
    assert len(events) == 1
    assert events[0]["updateId"] == "u-99"


def test_unknown_empty_text() -> None:
    db = StubDatabases()
    orch, _ = _orchestrator(db)
    response = asyncio.run(orch.handle(""))
    assert response.intent.value == "unknown"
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
    assert "warning" in s.lower() or "close" in s.lower()


def test_add_recurring_payment_flow() -> None:
    db = StubDatabases()
    orch, _ = _orchestrator(
        db,
        scripted_llm=[
            _router_pick(
                "add_recurring_payment",
                {
                    "name": "Rent",
                    "type": "expense",
                    "amount": 350000,
                    "currency": "TZS",
                    "category": "rent",
                    "billing_cycle": "monthly",
                    "interval_count": 1,
                    "start_date": "2026-06-01T00:00:00",
                    "next_due_date": "2026-06-01T00:00:00",
                    "auto_create_transaction": True,
                },
            ),
            "Scheduled rent for the 1st of every month.",
        ],
    )
    response = asyncio.run(orch.handle("rent is 350k every month starting the 1st"))
    assert response.intent.value == "add_recurring_payment"
    rp_docs = [
        d for (c, _), d in db.docs.items() if c == COLLECTION_RECURRING_PAYMENTS
    ]
    assert len(rp_docs) == 1
    assert rp_docs[0]["name"] == "Rent"
    assert rp_docs[0]["amount"] == 350000


def test_mark_recurring_paid_creates_transaction_and_advances() -> None:
    db = StubDatabases()
    _seed(db)
    _, _, _, rp_service, _, _, _ = _wire(db)
    rp = asyncio.run(
        rp_service.create(
            RecurringPaymentCreate(
                name="Netflix",
                type=TransactionType.EXPENSE,
                amount=15000,
                category="entertainment",
                start_date=date(2026, 6, 1),
            )
        )
    )
    original_next_due = rp["nextDueDate"]

    orch, _ = _orchestrator(
        db,
        scripted_llm=[
            _router_pick(
                "mark_recurring_paid",
                {
                    "document_id": rp["$id"],
                    "paid_date": "2026-06-01T00:00:00",
                    "create_transaction": True,
                },
            ),
            "Marked Netflix paid bro. Next due next month.",
        ],
    )
    response = asyncio.run(orch.handle("i paid netflix today"))
    assert response.intent.value == "mark_recurring_paid"
    assert "Netflix" in response.text
    tx_docs = [d for (c, _), d in db.docs.items() if c == COLLECTION_TRANSACTIONS]
    assert len(tx_docs) == 1
    assert tx_docs[0]["amount"] == 15000
    rp_after = next(
        d for (c, _), d in db.docs.items() if c == COLLECTION_RECURRING_PAYMENTS and d["$id"] == rp["$id"]
    )
    assert rp_after["lastPaidDate"] is not None
    assert rp_after["nextDueDate"] > original_next_due


def test_list_recurring_payments() -> None:
    db = StubDatabases()
    _seed(db)
    _, _, _, rp_service, _, _, _ = _wire(db)
    asyncio.run(
        rp_service.create(
            RecurringPaymentCreate(
                name="Gym",
                type=TransactionType.EXPENSE,
                amount=50000,
                category="health",
                start_date=date(2026, 6, 1),
            )
        )
    )
    orch, _ = _orchestrator(
        db,
        scripted_llm=[
            _router_pick("list_recurring_payments", {"status": "active"}),
            "Active: Gym 50,000 TZS monthly.",
        ],
    )
    response = asyncio.run(orch.handle("what subscriptions do i have?"))
    assert response.intent.value == "list_recurring_payments"
    assert "Gym" in response.text


def test_router_picks_no_tool_for_pure_chat() -> None:
    db = StubDatabases()
    orch, llm = _orchestrator(
        db,
        scripted_llm=[
            _router_no_tool("chill bro, what did you spend?"),
            "chill bro, what did you spend?",
        ],
    )
    response = asyncio.run(orch.handle("i'm bored today"))
    assert response.intent.value == "bestie_chat"
    assert response.text
    assert len(response.tool_calls) == 0
    assert len(llm.calls) >= 1


def test_router_skips_unknown_tool() -> None:
    db = StubDatabases()
    orch, _ = _orchestrator(
        db,
        scripted_llm=[
            json.dumps({"tool": "magic_wand", "args": {}, "reason": "test"}),
            "fallback reply",
        ],
    )
    response = asyncio.run(orch.handle("do something"))
    assert response.intent.value == "bestie_chat"
    assert response.text
    assert len(response.tool_calls) == 0


def test_router_handles_invalid_json() -> None:
    db = StubDatabases()
    orch, _ = _orchestrator(db, scripted_llm=["not json at all", "fallback reply"])
    response = asyncio.run(orch.handle("hi"))
    assert response.intent.value == "bestie_chat"
    assert response.text
