"""Regression tests for the audit fixes.

Each test pins a behavior that previously regressed silently: query
truncation, stale confirmations, double-processing, memory ordering,
safety bypasses, and retry storms.
"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import date, datetime, timezone

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

import httpx
import pytest

from pedro.app.agent.context import ContextLoader, EventLogger, Memory
from pedro.app.agent.extraction import _parse_amount
from pedro.app.agent.llm import LLMClient, LLMError, StubLLM
from pedro.app.agent.orchestrator import Orchestrator
from pedro.app.agent.safety import NEVER_TARGET_FALLBACK, enforce_never_target
from pedro.app.agent.tool_router import ToolRouter
from pedro.app.agent.tools import build_default_registry
from pedro.app.appwrite.ids import (
    COLLECTION_BUDGETS,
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
from pedro.app.finance.accounts import AccountsService
from pedro.app.finance.budgets import BudgetsService
from pedro.app.finance.categories import CategoriesService
from pedro.app.finance.correction_rules import CorrectionRulesService
from pedro.app.finance.goals import GoalsService
from pedro.app.finance.recurring_payments import RecurringPaymentsService
from pedro.app.finance.reports import cashflow_forecast, period_summary
from pedro.app.finance.schemas import (
    BudgetCreate,
    BudgetPeriod,
    RecurringPaymentCreate,
    TransactionCreate,
    TransactionType,
)
from pedro.app.finance.transactions import TransactionsService
from pedro.app.telegram.idempotency import claim_update
from pedro.app.tests.stubs import StubDatabases


def _run(coro):
    return asyncio.run(coro)


def _seed_categories(db: StubDatabases) -> None:
    async def seed() -> None:
        for slug, label, kind in [
            ("food", "Food", "expense"),
            ("transport", "Transport", "expense"),
            ("salary", "Salary", "income"),
            ("entertainment", "Entertainment", "expense"),
            ("other_expense", "Other", "expense"),
            ("other_income", "Other Income", "income"),
        ]:
            await db.create_document(
                "pedro_prod",
                "categories",
                None,
                {"slug": slug, "label": label, "kind": kind, "isSystem": True},
            )

    _run(seed())


# ---------------------------------------------------------------------------
# Pagination: list_all must walk past Appwrite's page cap.
# ---------------------------------------------------------------------------


class _PagingDB:
    """Fake Appwrite that honors limit + cursorAfter like the real server."""

    def __init__(self, docs: list[dict]) -> None:
        self.docs = docs
        self.calls = 0

    async def list_documents(self, database_id, collection_id, queries=None):
        self.calls += 1
        limit = 25
        cursor = None
        for q in queries or []:
            parsed = json.loads(q)
            if parsed.get("method") == "limit":
                limit = parsed["values"][0]
            if parsed.get("method") == "cursorAfter":
                cursor = parsed["values"][0]
        start = 0
        if cursor is not None:
            ids = [d["$id"] for d in self.docs]
            start = ids.index(cursor) + 1
        page = self.docs[start : start + limit]
        return {"documents": page, "total": len(self.docs)}


def test_list_all_paginates_past_page_cap() -> None:
    docs = [{"$id": f"tx{i:04d}", "amount": 1} for i in range(250)]
    repo = TransactionsRepository(_PagingDB(docs), "pedro_prod")
    out = _run(repo.list_all())
    assert len(out) == 250
    assert len({d["$id"] for d in out}) == 250


def test_list_all_terminates_when_server_ignores_cursor() -> None:
    class _BrokenDB:
        async def list_documents(self, database_id, collection_id, queries=None):
            # Always returns the same full page regardless of cursor.
            return {"documents": [{"$id": f"d{i}"} for i in range(100)]}

    repo = TransactionsRepository(_BrokenDB(), "pedro_prod")
    out = _run(repo.list_all())
    assert len(out) == 100


# ---------------------------------------------------------------------------
# Money math: currency-aware balances, end-of-day budget boundary,
# adjustments + opening balances in reports.
# ---------------------------------------------------------------------------


def test_balances_ignore_foreign_currency_transactions() -> None:
    db = StubDatabases()
    _seed_categories(db)
    tx_repo = TransactionsRepository(db, "pedro_prod")
    accounts = AccountsService(AccountsRepository(db, "pedro_prod"), tx_repo, "pedro_prod")
    cats = CategoriesService(CategoriesRepository(db, "pedro_prod"))
    tx_service = TransactionsService(tx_repo, cats, "pedro_prod", accounts_service=accounts)
    account = _run(
        accounts.create(
            name="Wallet", account_type="cash", opening_balance=100000, is_default=True
        )
    )
    _run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=10000,
                category="food",
                date=datetime(2026, 6, 1, 12, 0),
                account_id=account["$id"],
            )
        )
    )
    _run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=50,
                currency="USD",
                category="food",
                date=datetime(2026, 6, 1, 13, 0),
                account_id=account["$id"],
            )
        )
    )
    balances = _run(accounts.balances())
    assert balances["accounts"][0]["balance"] == 90000
    assert balances["totals_by_currency"] == {"TZS": 90000}


def test_budget_counts_expense_late_on_final_day() -> None:
    db = StubDatabases()
    _seed_categories(db)
    tx_repo = TransactionsRepository(db, "pedro_prod")
    cats = CategoriesService(CategoriesRepository(db, "pedro_prod"))
    tx_service = TransactionsService(tx_repo, cats, "pedro_prod")
    budgets = BudgetsService(BudgetsRepository(db, "pedro_prod"), tx_repo, cats, "pedro_prod")
    budget = _run(
        budgets.create(
            BudgetCreate(
                name="Food June",
                category="food",
                amount=100000,
                period=BudgetPeriod.MONTHLY,
                period_start=date(2026, 6, 1),
                period_end=date(2026, 6, 30),
            )
        )
    )
    _run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=30000,
                category="food",
                date=datetime(2026, 6, 30, 21, 30),
            )
        )
    )
    status = _run(budgets.get_status(budget["$id"]))
    assert status["spent"] == 30000


def test_period_summary_closing_balance_includes_adjustments_and_openings() -> None:
    db = StubDatabases()
    _seed_categories(db)
    tx_repo = TransactionsRepository(db, "pedro_prod")
    account_repo = AccountsRepository(db, "pedro_prod")
    accounts = AccountsService(account_repo, tx_repo, "pedro_prod")
    cats = CategoriesService(CategoriesRepository(db, "pedro_prod"))
    tx_service = TransactionsService(tx_repo, cats, "pedro_prod")
    budgets = BudgetsService(BudgetsRepository(db, "pedro_prod"), tx_repo, cats, "pedro_prod")
    goals = GoalsService(GoalsRepository(db, "pedro_prod"), "pedro_prod")
    _run(
        accounts.create(name="Wallet", account_type="cash", opening_balance=50000, is_default=True)
    )
    _run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.INCOME,
                amount=100000,
                category="salary",
                date=datetime(2026, 6, 1, 9, 0),
            )
        )
    )
    _run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.ADJUSTMENT,
                amount=5000,
                category="other_income",
                date=datetime(2026, 6, 2, 9, 0),
            )
        )
    )
    summary = _run(
        period_summary(
            tx_repo, budgets, goals, days=3, today=date(2026, 6, 3), accounts_repo=account_repo
        )
    )
    assert summary["closing_balance"] == 50000 + 100000 + 5000


def test_cashflow_forecast_projects_recurring_income() -> None:
    db = StubDatabases()
    _seed_categories(db)
    tx_repo = TransactionsRepository(db, "pedro_prod")
    rp_repo = RecurringPaymentsRepository(db, "pedro_prod")
    cats = CategoriesService(CategoriesRepository(db, "pedro_prod"))
    budgets = BudgetsService(BudgetsRepository(db, "pedro_prod"), tx_repo, cats, "pedro_prod")
    goals = GoalsService(GoalsRepository(db, "pedro_prod"), "pedro_prod")
    rp_service = RecurringPaymentsService(rp_repo, tx_repo, cats, "pedro_prod")
    _run(
        rp_service.create(
            RecurringPaymentCreate(
                name="Salary",
                type=TransactionType.INCOME,
                amount=300000,
                category="salary",
                start_date=date(2026, 6, 1),
                next_due_date=date(2026, 6, 25),
            )
        )
    )
    forecast = _run(
        cashflow_forecast(
            tx_repo, budgets, goals, days=30, today=date(2026, 6, 10), recurring_repo=rp_repo
        )
    )
    assert forecast["projected_income"] == 300000


# ---------------------------------------------------------------------------
# Recurring payments: idempotent mark_paid, status check, wired tx service.
# ---------------------------------------------------------------------------


def _rp_setup(db: StubDatabases, *, with_accounts: bool = False):
    _seed_categories(db)
    tx_repo = TransactionsRepository(db, "pedro_prod")
    cats = CategoriesService(CategoriesRepository(db, "pedro_prod"))
    accounts = (
        AccountsService(AccountsRepository(db, "pedro_prod"), tx_repo, "pedro_prod")
        if with_accounts
        else None
    )
    tx_service = TransactionsService(tx_repo, cats, "pedro_prod", accounts_service=accounts)
    rp_service = RecurringPaymentsService(
        RecurringPaymentsRepository(db, "pedro_prod"),
        tx_repo,
        cats,
        "pedro_prod",
        transactions_service=tx_service,
    )
    return rp_service


def test_mark_paid_twice_same_day_creates_one_transaction() -> None:
    db = StubDatabases()
    rp_service = _rp_setup(db)
    rp = _run(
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
    first = _run(rp_service.mark_paid(rp["$id"], paid_date=date(2026, 6, 1)))
    second = _run(rp_service.mark_paid(rp["$id"], paid_date=date(2026, 6, 1)))
    assert second.get("already_paid") is True
    assert second["transaction"] is None
    assert second["next_due_date"] == first["next_due_date"]
    tx_docs = [d for (c, _), d in db.docs.items() if c == COLLECTION_TRANSACTIONS]
    assert len(tx_docs) == 1


def test_mark_paid_refuses_non_active_payment() -> None:
    db = StubDatabases()
    rp_service = _rp_setup(db)
    rp = _run(
        rp_service.create(
            RecurringPaymentCreate(
                name="Gym",
                type=TransactionType.EXPENSE,
                amount=50000,
                category="entertainment",
                start_date=date(2026, 6, 1),
            )
        )
    )
    _run(rp_service._repo.update(rp["$id"], {"status": "paused"}))
    with pytest.raises(ValueError):
        _run(rp_service.mark_paid(rp["$id"]))


def test_mark_paid_transaction_gets_default_account() -> None:
    db = StubDatabases()
    rp_service = _rp_setup(db, with_accounts=True)
    rp = _run(
        rp_service.create(
            RecurringPaymentCreate(
                name="Rent",
                type=TransactionType.EXPENSE,
                amount=350000,
                category="other_expense",
                start_date=date(2026, 6, 1),
            )
        )
    )
    result = _run(rp_service.mark_paid(rp["$id"], paid_date=date(2026, 6, 1)))
    assert result["transaction"].get("accountId")


# ---------------------------------------------------------------------------
# Orchestrator: confirmation gates and stale pending actions.
# ---------------------------------------------------------------------------


def _orchestrator(db: StubDatabases, scripted_llm: list[str]):
    _seed_categories(db)
    cats = CategoriesService(CategoriesRepository(db, "pedro_prod"))
    tx_repo = TransactionsRepository(db, "pedro_prod")
    accounts = AccountsService(AccountsRepository(db, "pedro_prod"), tx_repo, "pedro_prod")
    correction_rules = CorrectionRulesService(CorrectionRulesRepository(db, "pedro_prod"))
    tx_service = TransactionsService(
        tx_repo, cats, "pedro_prod", accounts_service=accounts,
        correction_rules_service=correction_rules,
    )
    budget_repo = BudgetsRepository(db, "pedro_prod")
    budget_service = BudgetsService(budget_repo, tx_repo, cats, "pedro_prod")
    goal_service = GoalsService(GoalsRepository(db, "pedro_prod"), "pedro_prod")
    settings_repo = SettingsRepository(db, "pedro_prod")
    owner_repo = OwnerProfileRepository(db, "pedro_prod")
    memories_repo = MemoriesRepository(db, "pedro_prod")
    events_repo = ConversationEventsRepository(db, "pedro_prod")
    rp_service = RecurringPaymentsService(
        RecurringPaymentsRepository(db, "pedro_prod"), tx_repo, cats, "pedro_prod",
        transactions_service=tx_service,
    )

    registry = build_default_registry(
        transactions_service=tx_service,
        budgets_service=budget_service,
        goals_service=goal_service,
        settings_service=settings_repo,
        report_service=None,
        accounts_service=accounts,
        owner_profile_repo=owner_repo,
        recurring_payments_service=rp_service,
        correction_rules_service=correction_rules,
        categories_service=cats,
    )
    llm = StubLLM(scripted=scripted_llm)
    router = ToolRouter(llm, registry, live_data_provider=None)
    context_loader = ContextLoader(
        owner_repo=owner_repo,
        settings_repo=settings_repo,
        budgets_service=budget_service,
        goals_service=goal_service,
        memories_repo=memories_repo,
    )
    return Orchestrator(
        context_loader=context_loader,
        tools=registry,
        memory=Memory(memories_repo),
        event_logger=EventLogger(events_repo),
        router=router,
        llm=llm,
    )


def _router_pick(tool: str, args: dict) -> str:
    return json.dumps({"tool": tool, "args": args, "reason": "test"})


def _router_no_tool(reply: str = "yo") -> str:
    return json.dumps({"tool": None, "reply": reply, "reason": "chat"})


def test_delete_budget_requires_confirmation() -> None:
    db = StubDatabases()
    orch = _orchestrator(db, [])
    budgets = BudgetsService(
        BudgetsRepository(db, "pedro_prod"),
        TransactionsRepository(db, "pedro_prod"),
        CategoriesService(CategoriesRepository(db, "pedro_prod")),
        "pedro_prod",
    )
    budget = _run(
        budgets.create(
            BudgetCreate(
                name="Food",
                category="food",
                amount=100000,
                period_start=date(2026, 6, 1),
                period_end=date(2026, 6, 30),
            )
        )
    )
    orch._router._llm = StubLLM(  # rewire scripted router decision
        scripted=[_router_pick("delete_budget", {"budget_id": budget["$id"]})]
    )
    first = _run(orch.handle("delete the food budget"))
    assert "yes" in first.text.lower()
    budget_docs = [d for (c, _), d in db.docs.items() if c == COLLECTION_BUDGETS]
    assert len(budget_docs) == 1  # not deleted without confirmation

    second = _run(orch.handle("yes"))
    budget_docs = [d for (c, _), d in db.docs.items() if c == COLLECTION_BUDGETS]
    assert budget_docs == []
    assert second.tool_calls and second.tool_calls[0]["name"] == "delete_budget"


def test_stale_pending_delete_never_fires_on_later_yes() -> None:
    db = StubDatabases()
    _seed_categories(db)
    cats = CategoriesService(CategoriesRepository(db, "pedro_prod"))
    tx_repo = TransactionsRepository(db, "pedro_prod")
    tx_service = TransactionsService(tx_repo, cats, "pedro_prod")
    tx = _run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=15000,
                category="food",
                date=datetime(2026, 6, 1, 12, 0),
            )
        )
    )
    orch = _orchestrator(
        db,
        [
            _router_pick("delete_transaction", {"document_id": tx["$id"]}),
            _router_no_tool("all good bro"),  # unrelated message routed normally
            "all good bro",  # reply crafting for the unrelated message
            _router_no_tool("nothing pending"),  # the later "yes" routes normally
            "nothing pending",
        ],
    )
    first = _run(orch.handle("delete that lunch"))
    assert "yes" in first.text.lower()
    # Owner changes the subject — the pending delete must be dropped.
    _run(orch.handle("how was your day"))
    # A later, unrelated "yes" must not delete anything.
    _run(orch.handle("yes"))
    tx_docs = [d for (c, _), d in db.docs.items() if c == COLLECTION_TRANSACTIONS]
    assert len(tx_docs) == 1


# ---------------------------------------------------------------------------
# Account resolution: transfers ask for a destination, names resolve to ids,
# unspecified accounts fall back to the default.
# ---------------------------------------------------------------------------


def _accounts_for(db: StubDatabases) -> AccountsService:
    return AccountsService(
        AccountsRepository(db, "pedro_prod"),
        TransactionsRepository(db, "pedro_prod"),
        "pedro_prod",
    )


def test_transfer_without_destination_asks_then_completes_on_pick() -> None:
    db = StubDatabases()
    today_iso = datetime(2026, 6, 10, 12, 0).isoformat()
    orch = _orchestrator(
        db,
        [
            _router_pick(
                "add_transaction",
                {
                    "type": "transfer",
                    "amount": 50000,
                    "category": "other_expense",
                    "date": today_iso,
                },
            ),
        ],
    )
    accounts = _accounts_for(db)
    wallet = _run(
        accounts.create(
            name="Main Wallet", account_type="cash", opening_balance=100000, is_default=True
        )
    )
    savings = _run(accounts.create(name="Savings", account_type="savings", opening_balance=0))

    first = _run(orch.handle("move 50k to my other account"))
    assert "which account" in first.text.lower()
    assert "Savings" in first.text
    tx_docs = [d for (c, _), d in db.docs.items() if c == COLLECTION_TRANSACTIONS]
    assert tx_docs == []  # nothing logged until the owner picks

    _run(orch.handle("savings"))
    tx_docs = [d for (c, _), d in db.docs.items() if c == COLLECTION_TRANSACTIONS]
    assert len(tx_docs) == 1
    assert tx_docs[0]["destinationAccountId"] == savings["$id"]
    assert tx_docs[0]["accountId"] == wallet["$id"]  # default picked as source

    balances = _run(accounts.balances())
    by_name = {r["account"]["name"]: r["balance"] for r in balances["accounts"]}
    assert by_name == {"Main Wallet": 50000, "Savings": 50000}


def test_transfer_with_named_destination_resolves_directly() -> None:
    db = StubDatabases()
    today_iso = datetime(2026, 6, 10, 12, 0).isoformat()
    orch = _orchestrator(
        db,
        [
            _router_pick(
                "add_transaction",
                {
                    "type": "transfer",
                    "amount": 20000,
                    "category": "other_expense",
                    "date": today_iso,
                    "destination_account_id": "savings",
                },
            ),
            "Moved it, bro.",
        ],
    )
    accounts = _accounts_for(db)
    _run(
        accounts.create(
            name="Main Wallet", account_type="cash", opening_balance=100000, is_default=True
        )
    )
    savings = _run(accounts.create(name="Savings", account_type="savings", opening_balance=0))

    _run(orch.handle("move 20k to savings"))
    tx_docs = [d for (c, _), d in db.docs.items() if c == COLLECTION_TRANSACTIONS]
    assert len(tx_docs) == 1
    assert tx_docs[0]["destinationAccountId"] == savings["$id"]


def test_expense_with_account_name_resolves_to_id() -> None:
    db = StubDatabases()
    today_iso = datetime(2026, 6, 10, 12, 0).isoformat()
    orch = _orchestrator(
        db,
        [
            _router_pick(
                "add_transaction",
                {
                    "type": "expense",
                    "amount": 5000,
                    "category": "food",
                    "date": today_iso,
                    "account_id": "m-pesa",
                },
            ),
            "Logged it.",
        ],
    )
    accounts = _accounts_for(db)
    _run(
        accounts.create(name="Main Wallet", account_type="cash", opening_balance=0, is_default=True)
    )
    mpesa = _run(accounts.create(name="M-Pesa", account_type="mobile_money", opening_balance=30000))

    _run(orch.handle("spent 5k on lunch from m-pesa"))
    tx_docs = [d for (c, _), d in db.docs.items() if c == COLLECTION_TRANSACTIONS]
    assert len(tx_docs) == 1
    assert tx_docs[0]["accountId"] == mpesa["$id"]


def test_transfer_with_single_account_gets_clear_error() -> None:
    db = StubDatabases()
    today_iso = datetime(2026, 6, 10, 12, 0).isoformat()
    orch = _orchestrator(
        db,
        [
            _router_pick(
                "add_transaction",
                {
                    "type": "transfer",
                    "amount": 50000,
                    "category": "other_expense",
                    "date": today_iso,
                },
            ),
        ],
    )
    accounts = _accounts_for(db)
    _run(
        accounts.create(
            name="Main Wallet", account_type="cash", opening_balance=100000, is_default=True
        )
    )
    response = _run(orch.handle("move 50k to savings"))
    assert "create account" in response.text.lower()
    tx_docs = [d for (c, _), d in db.docs.items() if c == COLLECTION_TRANSACTIONS]
    assert tx_docs == []


def test_account_pick_cancels_when_owner_changes_subject() -> None:
    db = StubDatabases()
    today_iso = datetime(2026, 6, 10, 12, 0).isoformat()
    orch = _orchestrator(
        db,
        [
            _router_pick(
                "add_transaction",
                {
                    "type": "transfer",
                    "amount": 50000,
                    "category": "other_expense",
                    "date": today_iso,
                },
            ),
            _router_no_tool("all good"),
            "all good",
        ],
    )
    accounts = _accounts_for(db)
    _run(
        accounts.create(
            name="Main Wallet", account_type="cash", opening_balance=100000, is_default=True
        )
    )
    _run(accounts.create(name="Savings", account_type="savings", opening_balance=0))

    first = _run(orch.handle("move 50k over"))
    assert "which account" in first.text.lower()
    _run(orch.handle("actually never mind, how are you"))
    tx_docs = [d for (c, _), d in db.docs.items() if c == COLLECTION_TRANSACTIONS]
    assert tx_docs == []


# ---------------------------------------------------------------------------
# Short-term conversation memory: message 2 must see message 1 even with no
# vector store, in both the router prompt and the reply-crafting prompt.
# ---------------------------------------------------------------------------


def test_router_prompt_includes_previous_exchange_without_vector_store() -> None:
    db = StubDatabases()
    orch = _orchestrator(
        db,
        [
            _router_no_tool("aight, lunch noted"),
            "aight, lunch noted",
            _router_no_tool("gotcha"),
            "gotcha",
        ],
    )
    _run(orch.handle("i spent 10k on lunch at mama ntilie"))
    _run(orch.handle("actually make that 12k"))
    router_call_2 = orch._llm.calls[2]
    content = router_call_2["messages"][1]["content"]
    assert "i spent 10k on lunch at mama ntilie" in content
    assert "aight, lunch noted" in content


def test_reply_crafting_sees_previous_exchange() -> None:
    db = StubDatabases()
    orch = _orchestrator(
        db,
        [
            _router_no_tool("aight, lunch noted"),
            "aight, lunch noted",
            _router_no_tool("gotcha"),
            "gotcha",
        ],
    )
    _run(orch.handle("i spent 10k on lunch at mama ntilie"))
    _run(orch.handle("actually make that 12k"))
    craft_call_2 = orch._llm.calls[3]
    content = craft_call_2["messages"][1]["content"]
    assert "Recent conversation" in content
    assert "i spent 10k on lunch at mama ntilie" in content


def test_confirmation_prompts_enter_conversation_memory() -> None:
    db = StubDatabases()
    _seed_categories(db)
    cats = CategoriesService(CategoriesRepository(db, "pedro_prod"))
    tx_repo = TransactionsRepository(db, "pedro_prod")
    tx_service = TransactionsService(tx_repo, cats, "pedro_prod")
    tx = _run(
        tx_service.add(
            TransactionCreate(
                type=TransactionType.EXPENSE,
                amount=15000,
                category="food",
                date=datetime(2026, 6, 1, 12, 0),
            )
        )
    )
    orch = _orchestrator(
        db,
        [_router_pick("delete_transaction", {"document_id": tx["$id"]})],
    )
    _run(orch.handle("delete that lunch expense"))
    roles = [(t["role"], t["content"]) for t in orch._turn_buffer]
    assert ("user", "delete that lunch expense") in roles
    assert any(role == "assistant" and "Delete" in content for role, content in roles)


# ---------------------------------------------------------------------------
# Idempotency claim
# ---------------------------------------------------------------------------


def test_claim_update_returns_false_on_duplicate() -> None:
    class _ConflictDB:
        async def create_document(self, **_kwargs):
            raise RuntimeError("Document with the requested ID already exists.")

    ok = _run(
        claim_update(_ConflictDB(), database_id="pedro_prod", update_id="42")  # type: ignore[arg-type]
    )
    assert ok is False


def test_claim_update_fails_open_on_other_errors() -> None:
    class _FlakyDB:
        async def create_document(self, **_kwargs):
            raise RuntimeError("appwrite 502")

    ok = _run(
        claim_update(_FlakyDB(), database_id="pedro_prod", update_id="42")  # type: ignore[arg-type]
    )
    assert ok is True


# ---------------------------------------------------------------------------
# Safety: block, not annotate; word boundaries.
# ---------------------------------------------------------------------------


def test_enforce_never_target_blocks_flagged_text() -> None:
    out = enforce_never_target("you broke-ass spender")
    assert out == NEVER_TARGET_FALLBACK
    assert "broke-ass" not in out


def test_enforce_never_target_word_boundaries() -> None:
    # "fat" must not flag "fattening up the savings account".
    text = "Nice — you're fattening up the savings account, bro."
    assert enforce_never_target(text) == text


# ---------------------------------------------------------------------------
# Qdrant memory: latest turns, full scroll, expired purge.
# ---------------------------------------------------------------------------


class _FakePoint:
    def __init__(self, pid: str, payload: dict) -> None:
        self.id = pid
        self.payload = payload


class _FakeQdrant:
    def __init__(self, points: list[_FakePoint]) -> None:
        self.points = points
        self.deleted: list[str] = []

    def scroll(
        self, *, collection_name, scroll_filter, limit, with_payload, with_vectors, offset=None
    ):
        start = 0 if offset is None else int(offset)
        page = self.points[start : start + limit]
        next_offset = start + limit if start + limit < len(self.points) else None
        return page, next_offset

    def delete(self, *, collection_name, points_selector):
        self.deleted.extend(str(p) for p in points_selector.points)


def test_recent_turns_returns_latest_across_pages() -> None:
    from pedro.app.agent.memory_store import QdrantMemoryStore

    # 500 turns, oldest stored last so single-page reads would miss the
    # newest ones entirely.
    points = [
        _FakePoint(
            f"p{i}",
            {
                "kind": "turn",
                "chat_id": "owner",
                "content": f"turn {i}",
                "created_at": f"2026-06-0{1 + (i % 9)}T00:00:{i % 60:02d}+00:00",
                "importance": 2,
            },
        )
        for i in range(500)
    ]
    # Oldest first in scroll order, so the newest turns sit on the last
    # scroll page — a single-page read would never see them.
    points.sort(key=lambda p: p.payload["created_at"])
    store = QdrantMemoryStore(_FakeQdrant(points), collection_name="t", embedding=None)  # type: ignore[arg-type]
    turns = _run(store.recent_turns(chat_id="owner", limit=5))
    newest = max(p.payload["created_at"] for p in points)
    assert turns[-1].created_at == newest


def test_recent_purges_expired_points() -> None:
    from pedro.app.agent.memory_store import QdrantMemoryStore

    fresh = _FakePoint(
        "fresh",
        {
            "kind": "turn",
            "chat_id": "owner",
            "content": "hello",
            "created_at": "2026-06-09T00:00:00+00:00",
            "importance": 2,
        },
    )
    expired = _FakePoint(
        "expired",
        {
            "kind": "turn",
            "chat_id": "owner",
            "content": "old",
            "created_at": "2026-01-01T00:00:00+00:00",
            "expires_at": "2026-02-01T00:00:00+00:00",
            "importance": 2,
        },
    )
    client = _FakeQdrant([fresh, expired])
    store = QdrantMemoryStore(client, collection_name="t", embedding=None)  # type: ignore[arg-type]
    turns = _run(store.recent_turns(chat_id="owner", limit=10))
    assert [t.id for t in turns] == ["fresh"]
    assert client.deleted == ["expired"]


# ---------------------------------------------------------------------------
# Proactive message flood control
# ---------------------------------------------------------------------------


def _scheduled_repo(db: StubDatabases):
    from pedro.app.appwrite.repositories import ScheduledMessagesRepository

    return ScheduledMessagesRepository(db, "pedro_prod")


def _plan_runner(db: StubDatabases):
    from pedro.app.scheduler.runner import ProactivePlanRunner

    return ProactivePlanRunner(
        scheduled_repo=_scheduled_repo(db),
        owner_repo=OwnerProfileRepository(db, "pedro_prod"),
        settings_repo=SettingsRepository(db, "pedro_prod"),
        budgets_service=BudgetsService(
            BudgetsRepository(db, "pedro_prod"),
            TransactionsRepository(db, "pedro_prod"),
            CategoriesService(CategoriesRepository(db, "pedro_prod")),
            "pedro_prod",
        ),
        goals_service=GoalsService(GoalsRepository(db, "pedro_prod"), "pedro_prod"),
        tx_repo=TransactionsRepository(db, "pedro_prod"),
        memories_repo=MemoriesRepository(db, "pedro_prod"),
        events_repo=ConversationEventsRepository(db, "pedro_prod"),
    )


def test_planner_keeps_single_pending_checkin() -> None:
    async def run() -> None:
        from pedro.app.appwrite.ids import COLLECTION_SCHEDULED_MESSAGES

        db = StubDatabases()
        runner = _plan_runner(db)
        now = datetime(2026, 6, 10, 12, 0, tzinfo=timezone.utc)
        # Planner runs every 5 minutes — simulate several cycles.
        for minutes in (0, 5, 10, 15):
            await runner.run_once(now_utc=now.replace(minute=minutes))
        checkins = [
            d
            for (c, _), d in db.docs.items()
            if c == COLLECTION_SCHEDULED_MESSAGES and d.get("kind") == "random_checkin"
        ]
        assert len(checkins) == 1

    asyncio.run(run())


def test_planner_does_not_rewarn_same_budget_same_day_after_sent() -> None:
    db = StubDatabases()
    _seed_categories(db)

    async def run() -> None:
        from pedro.app.appwrite.ids import COLLECTION_SCHEDULED_MESSAGES

        db.docs[("budgets", "b1")] = {
            "$id": "b1",
            "$collectionId": "budgets",
            "name": "Food",
            "categoryId": "food",
            "amount": 100_000,
            "period": "monthly",
            "periodStart": "2026-06-01",
            "periodEnd": "2026-06-30",
            "warningThreshold": 0.75,
            "hardLimitThreshold": 1.0,
            "status": "active",
        }
        db.docs[("transactions", "t1")] = {
            "$id": "t1",
            "$collectionId": "transactions",
            "type": "expense",
            "amount": 90_000,
            "categoryId": "food",
            "currency": "TZS",
            "date": "2026-06-10T10:00:00+00:00",
        }
        runner = _plan_runner(db)
        now = datetime(2026, 6, 10, 12, 0, tzinfo=timezone.utc)
        await runner.run_once(now_utc=now)
        warnings = [
            (key, d)
            for (c, key), d in db.docs.items()
            if c == COLLECTION_SCHEDULED_MESSAGES and d.get("kind") == "threshold_warning"
        ]
        assert len(warnings) == 1
        # Simulate the dispatcher sending it.
        doc_key, doc = warnings[0]
        doc["status"] = "sent"
        doc["sentAt"] = now.isoformat()
        # Five minutes later the budget is still over threshold — the old
        # code re-enqueued the same warning every cycle once sent.
        await runner.run_once(now_utc=now.replace(minute=5))
        warnings_after = [
            d
            for (c, _), d in db.docs.items()
            if c == COLLECTION_SCHEDULED_MESSAGES and d.get("kind") == "threshold_warning"
        ]
        assert len(warnings_after) == 1

    asyncio.run(run())


def test_dispatcher_enforces_daily_cap() -> None:
    async def run() -> None:
        from pedro.app.scheduler.dispatcher import MessageDispatcher
        from pedro.app.scheduler.enqueue import enqueue

        db = StubDatabases()
        repo = _scheduled_repo(db)
        now = datetime.now(timezone.utc)
        for i in range(4):  # default cap is 4/day
            await db.create_document(
                "pedro_prod",
                "scheduled_messages",
                f"sent{i}",
                {
                    "kind": "random_checkin",
                    "status": "sent",
                    "sentAt": now.isoformat(),
                    "scheduledFor": now.isoformat(),
                },
            )

        sent: list[str] = []

        async def send(chat_id: int, text: str) -> None:
            sent.append(text)

        dispatcher = MessageDispatcher(
            bot=None,  # type: ignore[arg-type]
            repo=repo,
            chat_id=1,
            send=send,
            settings_provider=lambda: {"quietHoursStart": "00:00", "quietHoursEnd": "00:00"},
        )
        doc = await enqueue(
            repo,
            kind="threshold_warning",
            payload={
                "tone": "bro",
                "budget_status": {
                    "budget": {"name": "Food", "amount": 100_000},
                    "spent": 110_000,
                    "hard_limit": True,
                },
            },
            run_at=now,
        )
        status = await dispatcher.dispatch(doc)
        assert status == "pending"
        assert sent == []
        updated = await repo.get(doc["$id"])
        assert updated["scheduledFor"] > now.isoformat()

    asyncio.run(run())


def test_dispatcher_cancels_when_proactive_disabled() -> None:
    async def run() -> None:
        from pedro.app.scheduler.dispatcher import MessageDispatcher
        from pedro.app.scheduler.enqueue import enqueue

        db = StubDatabases()
        repo = _scheduled_repo(db)
        sent: list[str] = []

        async def send(chat_id: int, text: str) -> None:
            sent.append(text)

        dispatcher = MessageDispatcher(
            bot=None,  # type: ignore[arg-type]
            repo=repo,
            chat_id=1,
            send=send,
            settings_provider=lambda: {"proactiveMessages": False},
        )
        doc = await enqueue(
            repo,
            kind="random_checkin",
            payload={"tone": "bro", "context": {}},
            run_at=datetime.now(timezone.utc),
        )
        status = await dispatcher.dispatch(doc)
        assert status == "cancelled"
        assert sent == []
        updated = await repo.get(doc["$id"])
        assert updated["status"] == "cancelled"

    asyncio.run(run())


def test_dispatcher_cooldown_blocks_back_to_back_checkins() -> None:
    async def run() -> None:
        from pedro.app.scheduler.dispatcher import MessageDispatcher
        from pedro.app.scheduler.enqueue import enqueue

        db = StubDatabases()
        repo = _scheduled_repo(db)
        now = datetime.now(timezone.utc)
        await db.create_document(
            "pedro_prod",
            "scheduled_messages",
            "prev",
            {
                "kind": "random_checkin",
                "status": "sent",
                "sentAt": now.isoformat(),
                "scheduledFor": now.isoformat(),
            },
        )
        llm = StubLLM(scripted=["yo bro how's the day going?"])
        sent: list[str] = []

        async def send(chat_id: int, text: str) -> None:
            sent.append(text)

        dispatcher = MessageDispatcher(
            bot=None,  # type: ignore[arg-type]
            repo=repo,
            chat_id=1,
            llm=llm,  # type: ignore[arg-type]
            send=send,
            settings_provider=lambda: {
                "quietHoursStart": "00:00",
                "quietHoursEnd": "00:00",
                "maxProactivePerDay": 10,
            },
        )
        doc = await enqueue(
            repo,
            kind="random_checkin",
            payload={"tone": "bro", "context": {}},
            run_at=now,
        )
        status = await dispatcher.dispatch(doc)
        assert status == "pending"
        assert sent == []

    asyncio.run(run())


def test_llm_checkin_personal_focus_excludes_money_talk() -> None:
    async def run() -> None:
        from pedro.app.scheduler.generators import llm_checkin

        llm = StubLLM(scripted=["Yo Alex, how was the gym sesh today?"])
        text = await llm_checkin(
            llm, context={"owner": {"displayName": "Alex"}}, tone="bro", focus="personal"
        )
        assert text
        prompt = llm.calls[0]["messages"][1]["content"]
        assert "Do NOT mention money" in prompt

    asyncio.run(run())


# ---------------------------------------------------------------------------
# LLM retry policy
# ---------------------------------------------------------------------------


def test_llm_does_not_retry_401() -> None:
    async def run() -> None:
        attempts = {"n": 0}

        async def handler(request: httpx.Request) -> httpx.Response:
            attempts["n"] += 1
            return httpx.Response(401, text="bad key")

        client = httpx.AsyncClient(
            base_url="https://api.example.com/v1",
            transport=httpx.MockTransport(handler),
        )
        real = LLMClient.__new__(LLMClient)
        real._api_key = "test"
        real._base_url = "https://api.example.com/v1"
        real._model = "m"
        real._timeout = 5.0
        real._max_retries = 3
        real._client = client

        with pytest.raises(LLMError):
            await real.chat([{"role": "user", "content": "x"}])
        assert attempts["n"] == 1

        await client.aclose()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# Amount parsing
# ---------------------------------------------------------------------------


def test_parse_amount_prefers_suffixed_number() -> None:
    assert _parse_amount("bought 2 pizzas for 15k") == 15000


def test_parse_amount_uses_largest_without_suffix() -> None:
    assert _parse_amount("spent 2000 on 3 beers") == 2000
