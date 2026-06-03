import asyncio
import json
import os
from datetime import date, datetime, timezone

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
    format_find_transactions,
    format_goal_status,
    format_period_summary,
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
    AccountsRepository,
    BudgetsRepository,
    CategoriesRepository,
    ConversationEventsRepository,
    CorrectionRulesRepository,
    GoalsRepository,
    MemoriesRepository,
    OwnerProfileRepository,
    RecurringPaymentsRepository,
    SettingsRepository,
    TransactionsRepository,
)
from pedro.app.finance.budgets import BudgetsService
from pedro.app.finance.accounts import AccountsService
from pedro.app.finance.categories import CategoriesService
from pedro.app.finance.correction_rules import CorrectionRulesService
from pedro.app.finance.goals import GoalsService
from pedro.app.finance.reports import compare_periods, period_summary, spending_anomalies, weekly_summary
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
    account_repo = AccountsRepository(db, "pedro_prod")
    budget_repo = BudgetsRepository(db, "pedro_prod")
    correction_repo = CorrectionRulesRepository(db, "pedro_prod")
    goal_repo = GoalsRepository(db, "pedro_prod")
    rp_repo = RecurringPaymentsRepository(db, "pedro_prod")
    settings_repo = SettingsRepository(db, "pedro_prod")
    accounts_service = AccountsService(account_repo, tx_repo, "pedro_prod")
    correction_rules_service = CorrectionRulesService(correction_repo)
    tx_service = TransactionsService(
        tx_repo,
        cats,
        "pedro_prod",
        accounts_service=accounts_service,
        correction_rules_service=correction_rules_service,
    )
    budget_service = BudgetsService(budget_repo, tx_repo, cats, "pedro_prod")
    goal_service = GoalsService(goal_repo, "pedro_prod")
    rp_service = RecurringPaymentsService(rp_repo, tx_repo, cats, "pedro_prod")
    report = _ReportProxy(tx_repo, budget_service, goal_service)
    return tx_service, budget_service, goal_service, rp_service, settings_repo, report, cats, accounts_service


class _ReportProxy:
    def __init__(self, tx_repo, budget_service, goal_service) -> None:
        self._tx = tx_repo
        self._b = budget_service
        self._g = goal_service

    async def weekly_summary(self) -> dict:
        return await weekly_summary(self._tx, self._b, self._g)

    async def period_summary(
        self,
        *,
        period: str | None = None,
        days: int | None = None,
        start_date=None,
        end_date=None,
        today=None,
    ) -> dict:
        return await period_summary(
            self._tx,
            self._b,
            self._g,
            period=period,
            days=days,
            start_date=start_date,
            end_date=end_date,
            today=today,
        )

    async def compare_periods(
        self,
        *,
        period: str | None = None,
        days: int | None = None,
        start_date=None,
        end_date=None,
        today=None,
    ) -> dict:
        return await compare_periods(
            self._tx,
            self._b,
            self._g,
            period=period,
            days=days,
            start_date=start_date,
            end_date=end_date,
            today=today,
        )

    async def spending_anomalies(
        self,
        *,
        days: int = 7,
        lookback_days: int = 30,
        min_amount: int = 10000,
        today=None,
    ) -> dict:
        return await spending_anomalies(
            self._tx,
            self._b,
            self._g,
            days=days,
            lookback_days=lookback_days,
            min_amount=min_amount,
            today=today,
        )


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
    tx_service, budget_service, goal_service, rp_service, settings_repo, report, cats, accounts_service = _wire(db)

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
        accounts_service=accounts_service,
        owner_profile_repo=owner_repo,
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
    today_iso = datetime.now(timezone.utc).isoformat()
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
    today_iso = datetime.now(timezone.utc).isoformat()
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
    _, budget_service, _, _, _, _, _, _ = _wire(db)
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
    _, _, goal_service, _, _, _, _, _ = _wire(db)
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
    _, _, _, _, settings_repo, _, _, _ = _wire(db)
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


def test_update_owner_profile_name() -> None:
    db = StubDatabases()
    orch, _ = _orchestrator(
        db,
        scripted_llm=[
            _router_pick("update_owner_profile", {"display_name": "Kepha"}),
            "Locked in. I'll call you Kepha.",
        ],
    )
    response = asyncio.run(orch.handle("my name is Kepha"))
    assert response.intent.value == "update_owner_profile"
    assert "Kepha" in response.text
    owner_docs = [d for (c, _), d in db.docs.items() if c == COLLECTION_OWNER_PROFILE]
    assert len(owner_docs) == 1
    assert owner_docs[0]["displayName"] == "Kepha"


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
    _, _, _, _, _, _, cats, _ = _wire(db)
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


def test_format_period_summary_three_days_includes_balance() -> None:
    db = StubDatabases()
    _seed(db)
    tx_service, _, _, _, _, report, _, _ = _wire(db)
    asyncio.run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.INCOME,
                amount=500000,
                category="salary",
                date=datetime(2026, 5, 31, 9, 0),
            )
        )
    )
    asyncio.run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=10000,
                category="food",
                date=datetime(2026, 6, 1, 12, 0),
            )
        )
    )
    asyncio.run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.INCOME,
                amount=40000,
                category="salary",
                date=datetime(2026, 6, 2, 9, 0),
            )
        )
    )
    asyncio.run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=5000,
                category="transport",
                date=datetime(2026, 6, 3, 18, 0),
            )
        )
    )
    result = asyncio.run(report.period_summary(days=3, today=date(2026, 6, 3)))
    text = format_period_summary(result)
    assert "balance 525,000" in text
    assert "2026-06-01: spent 10,000, income 0, net -10,000." in text


def test_find_transactions_formatter_shows_candidates() -> None:
    text = format_find_transactions(
        {
            "items": [
                {
                    "$id": "tx_1",
                    "type": "expense",
                    "amount": 15000,
                    "currency": "TZS",
                    "categoryId": "food",
                    "date": "2026-06-02T12:00:00",
                }
            ]
        }
    )
    assert "Found 1 matching transactions" in text
    assert "tx_1" in text


def test_update_transaction_flow() -> None:
    db = StubDatabases()
    _seed(db)
    tx_service, _, _, _, _, _, _, _ = _wire(db)
    tx = asyncio.run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=15000,
                category="food",
                date=datetime(2026, 6, 2, 12, 0),
            )
        )
    )
    orch, _ = _orchestrator(
        db,
        scripted_llm=[
            _router_pick(
                "update_transaction",
                {"document_id": tx["$id"], "category": "transport"},
            ),
            "Updated transaction: 15,000 TZS on transport.",
        ],
    )
    response = asyncio.run(orch.handle("actually that 15k was transport"))
    assert response.intent.value == "correction"
    tx_after = asyncio.run(tx_service.get(tx["$id"]))
    assert tx_after["categoryId"] == "transport"


def test_find_transactions_then_pick_candidate_for_delete() -> None:
    db = StubDatabases()
    _seed(db)
    tx_service, _, _, _, _, _, _, _ = _wire(db)
    tx_one = asyncio.run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=15000,
                category="food",
                date=datetime(2026, 6, 2, 12, 0),
            )
        )
    )
    tx_two = asyncio.run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=15000,
                category="transport",
                date=datetime(2026, 6, 3, 12, 0),
            )
        )
    )
    orch, _ = _orchestrator(
        db,
        scripted_llm=[
            _router_pick("find_transactions", {"amount": 15000, "limit": 5}),
        ],
    )
    first = asyncio.run(orch.handle("delete that 15k expense"))
    assert "Reply with the number" in first.text
    second = asyncio.run(orch.handle("2"))
    assert "Delete" in second.text
    third = asyncio.run(orch.handle("yes"))
    assert third.intent.value == "delete_transaction"
    remaining_ids = {
        d["$id"] for (c, _), d in db.docs.items() if c == COLLECTION_TRANSACTIONS
    }
    assert tx_one["$id"] in remaining_ids
    assert tx_two["$id"] not in remaining_ids


def test_find_transactions_then_pick_candidate_for_update() -> None:
    db = StubDatabases()
    _seed(db)
    tx_service, _, _, _, _, _, _, _ = _wire(db)
    tx_one = asyncio.run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=15000,
                category="food",
                date=datetime(2026, 6, 2, 12, 0),
            )
        )
    )
    asyncio.run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=15000,
                category="food",
                date=datetime(2026, 6, 3, 12, 0),
            )
        )
    )
    orch, _ = _orchestrator(
        db,
        scripted_llm=[
            _router_pick("find_transactions", {"amount": 15000, "limit": 5}),
        ],
    )
    first = asyncio.run(orch.handle("actually that 15k was transport"))
    assert "Reply with the number" in first.text
    second = asyncio.run(orch.handle("1"))
    assert "Update" in second.text
    third = asyncio.run(orch.handle("yes"))
    assert third.intent.value == "correction"
    tx_after = asyncio.run(tx_service.get(tx_one["$id"]))
    assert tx_after["categoryId"] == "transport"


def test_multi_step_plan_creates_account_logs_transaction_and_reports_balance() -> None:
    db = StubDatabases()
    orch, _ = _orchestrator(
        db,
        scripted_llm=[
            json.dumps(
                {
                    "steps": [
                        {
                            "tool": "create_account",
                            "args": {
                                "name": "M-Pesa",
                                "account_type": "mobile_money",
                                "currency": "TZS",
                                "opening_balance": 100000,
                                "is_default": True,
                            },
                        },
                        {
                            "tool": "add_transaction",
                            "args": {
                                "type": "expense",
                                "amount": 10000,
                                "account_id": "$step0.$id",
                                "category": "food",
                                "currency": "TZS",
                                "date": "2026-06-03T12:00:00",
                                "confidence": 1.0,
                            },
                        },
                        {"tool": "get_account_balances", "args": {}},
                    ],
                    "reason": "set up account, log spend, then report balances",
                }
            ),
            "Total balance: 90,000.",
        ],
    )
    response = asyncio.run(orch.handle("create my M-Pesa account with 100k then log 10k food and show balance"))
    assert response.intent.value == "account_balances"
    assert len(response.tool_calls) == 3
    assert "90,000" in response.text


def test_compare_period_summary_tool_flow() -> None:
    db = StubDatabases()
    orch, _ = _orchestrator(
        db,
        scripted_llm=[
            _router_pick("compare_period_summary", {"days": 3}),
            "Last 3 days: net 10,000. Previous: net 5,000. Change in net: 5,000.",
        ],
    )
    response = asyncio.run(orch.handle("compare my last 3 days with the previous 3 days"))
    assert response.intent.value == "compare_summary"
    assert "Change in net" in response.text


def test_event_logged() -> None:
    db = StubDatabases()
    today_iso = datetime.now(timezone.utc).isoformat()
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
    today_iso = datetime.now(timezone.utc).isoformat()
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
    _, _, _, rp_service, _, _, _, _ = _wire(db)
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
    _, _, _, rp_service, _, _, _, _ = _wire(db)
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
