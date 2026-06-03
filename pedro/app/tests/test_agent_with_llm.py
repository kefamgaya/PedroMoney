import asyncio
import json
import os
from datetime import UTC, date, datetime

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

from pedro.app.agent.context import (
    ContextLoader,
    EventLogger,
    Memory,
)
from pedro.app.agent.intents import Intent
from pedro.app.agent.llm import StubLLM
from pedro.app.agent.orchestrator import Orchestrator
from pedro.app.agent.prompts import (
    INTENT_CLASSIFIER_PROMPT,
    build_personality_system_prompt,
)
from pedro.app.agent.tool_router import ToolRouter
from pedro.app.agent.tools import build_default_registry
from pedro.app.appwrite.ids import COLLECTION_CATEGORIES
from pedro.app.appwrite.repositories import (
    AccountsRepository,
    BudgetsRepository,
    CategoriesRepository,
    ConversationEventsRepository,
    CorrectionRulesRepository,
    GoalsRepository,
    MemoriesRepository,
    OwnerProfileRepository,
    SettingsRepository,
    TransactionsRepository,
)
from pedro.app.finance.budgets import BudgetsService
from pedro.app.finance.accounts import AccountsService
from pedro.app.finance.categories import CategoriesService
from pedro.app.finance.correction_rules import CorrectionRulesService
from pedro.app.finance.goals import GoalsService
from pedro.app.finance.reports import compare_periods, period_summary, spending_anomalies, weekly_summary
from pedro.app.finance.schemas import BudgetCreate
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


def _router_pick(tool: str, args: dict | None = None, *, reason: str = "test") -> str:
    return json.dumps({"tool": tool, "args": args or {}, "reason": reason})


def _router_no_tool(reply: str = "yo") -> str:
    return json.dumps({"tool": None, "args": None, "reason": "just chat", "reply": reply})


def _build_orchestrator(
    db: StubDatabases,
    llm: StubLLM | None = None,
) -> tuple[Orchestrator, StubLLM | None]:
    _seed(db)
    cats = CategoriesService(CategoriesRepository(db, "pedro_prod"))
    tx_repo = TransactionsRepository(db, "pedro_prod")
    account_repo = AccountsRepository(db, "pedro_prod")
    budget_repo = BudgetsRepository(db, "pedro_prod")
    correction_repo = CorrectionRulesRepository(db, "pedro_prod")
    goal_repo = GoalsRepository(db, "pedro_prod")
    settings_repo = SettingsRepository(db, "pedro_prod")
    owner_repo = OwnerProfileRepository(db, "pedro_prod")
    memories_repo = MemoriesRepository(db, "pedro_prod")
    events_repo = ConversationEventsRepository(db, "pedro_prod")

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
    report_service = _ReportProxy(tx_repo, budget_service, goal_service)

    registry = build_default_registry(
        transactions_service=tx_service,
        budgets_service=budget_service,
        goals_service=goal_service,
        settings_service=settings_repo,
        report_service=report_service,
        accounts_service=accounts_service,
        owner_profile_repo=owner_repo,
    )

    context_loader = ContextLoader(
        owner_repo=owner_repo,
        settings_repo=settings_repo,
        budgets_service=budget_service,
        goals_service=goal_service,
        memories_repo=memories_repo,
    )
    memory = Memory(memories_repo)
    event_logger = EventLogger(events_repo)

    if llm is None:
        # Stub the router with a "no tool" decision so the orchestrator
        # falls through to the templated reply path. This mirrors the
        # behavior expected when LLM is disabled.
        no_llm = StubLLM(scripted=[_router_no_tool()])
        router = ToolRouter(no_llm, registry, live_data_provider=None)
        return (
            Orchestrator(
                context_loader=context_loader,
                tools=registry,
                memory=memory,
                event_logger=event_logger,
                router=router,
                llm=None,
            ),
            None,
        )

    router = ToolRouter(llm, registry, live_data_provider=None)
    return (
        Orchestrator(
            context_loader=context_loader,
            tools=registry,
            memory=memory,
            event_logger=event_logger,
            router=router,
            llm=llm,
        ),
        llm,
    )


def test_personality_prompt_contains_mode() -> None:
    gentle = build_personality_system_prompt(tone="gentle", roast_level=1, roast_enabled=True)
    assert "gentle" in gentle
    assert "Roast level is 1/5" in gentle

    roast = build_personality_system_prompt(tone="roast", roast_level=5, roast_enabled=True)
    assert "roast" in roast.lower()
    assert "Roast level is 5/5" in roast

    disabled = build_personality_system_prompt(tone="bro", roast_level=5, roast_enabled=False)
    assert "Roasts are disabled" in disabled


def test_intent_prompt_lists_allowed_intents() -> None:
    allowed = [i.value for i in Intent]
    prompt = INTENT_CLASSIFIER_PROMPT.format(allowed=", ".join(allowed))
    for intent_value in allowed:
        assert intent_value in prompt


def test_orchestrator_uses_llm_when_configured() -> None:
    db = StubDatabases()
    today_iso = datetime.now(UTC).isoformat()
    llm = StubLLM(
        scripted=[
            _router_pick(
                "add_transaction",
                {
                    "type": "expense",
                    "amount": 45000,
                    "category": "food",
                    "currency": "TZS",
                    "date": today_iso,
                    "confidence": 0.95,
                },
            ),
            "Yo, logged 45k on food. Discipline arc tomorrow, bro.",
        ]
    )
    orch, _ = _build_orchestrator(db, llm=llm)
    response = asyncio.run(orch.handle("I spent 45k on pizza"))
    assert response.source == "llm"
    assert "logged 45k" in response.text
    assert len(llm.calls) == 2
    reply_call = llm.calls[1]
    messages = reply_call["messages"]
    assert messages[0]["role"] == "system"
    assert "bro" in messages[0]["content"]
    assert "User said:" in messages[1]["content"]
    assert "amount" in messages[1]["content"]
    assert "45000" in messages[1]["content"]


def test_orchestrator_passes_tone_to_llm() -> None:
    db = StubDatabases()
    llm = StubLLM(scripted=[_router_no_tool(), "ok"])
    orch, _ = _build_orchestrator(db, llm=llm)
    asyncio.run(orch.handle("spent 25k on lunch"))
    reply_call = next(
        c for c in llm.calls if c["kwargs"].get("temperature", 0.7) > 0.3
    )
    system = reply_call["messages"][0]["content"]
    assert "bro" in system
    assert "Roast level is 3/5" in system


def test_orchestrator_reflects_settings_tone_in_system_prompt() -> None:
    db = StubDatabases()
    _seed(db)
    settings_repo = SettingsRepository(db, "pedro_prod")
    asyncio.run(
        settings_repo.upsert_default(
            {"tone": "roast", "roastLevel": 5, "roastEnabled": True}
        )
    )
    llm = StubLLM(scripted=[_router_no_tool(), "spicy reply"])
    orch, _ = _build_orchestrator(db, llm=llm)
    asyncio.run(orch.handle("spent 10k on snacks"))
    reply_call = next(
        c for c in llm.calls if c["kwargs"].get("temperature", 0.7) > 0.3
    )
    system = reply_call["messages"][0]["content"]
    assert "Tone: roast" in system
    assert "Roast level is 5/5" in system


def test_orchestrator_falls_back_to_template_when_llm_returns_empty() -> None:
    db = StubDatabases()
    today_iso = datetime.now(UTC).isoformat()
    llm = StubLLM(
        scripted=[
            _router_pick(
                "add_transaction",
                {
                    "type": "expense",
                    "amount": 45000,
                    "category": "food",
                    "currency": "TZS",
                    "date": today_iso,
                    "confidence": 0.95,
                },
            ),
            "",
        ]
    )
    orch, _ = _build_orchestrator(db, llm=llm)
    response = asyncio.run(orch.handle("I spent 45k on pizza"))
    assert response.source == "template"
    assert "Logged:" in response.text


def test_orchestrator_falls_back_when_llm_raises() -> None:
    class BrokenLLM(StubLLM):
        async def chat(self, messages, **kwargs):
            raise RuntimeError("network down")

    db = StubDatabases()
    orch, _ = _build_orchestrator(db, llm=BrokenLLM())
    response = asyncio.run(orch.handle("I spent 45k on pizza"))
    assert response.source == "template"


def test_orchestrator_uses_template_when_no_llm() -> None:
    db = StubDatabases()
    orch, _ = _build_orchestrator(db, llm=None)
    response = asyncio.run(orch.handle("I spent 45k on pizza"))
    assert response.source == "template"
    assert response.text


def test_llm_receives_budget_context() -> None:
    db = StubDatabases()
    _seed(db)
    cats = CategoriesService(CategoriesRepository(db, "pedro_prod"))
    tx_repo = TransactionsRepository(db, "pedro_prod")
    account_repo = AccountsRepository(db, "pedro_prod")
    budget_repo = BudgetsRepository(db, "pedro_prod")
    correction_repo = CorrectionRulesRepository(db, "pedro_prod")
    goal_repo = GoalsRepository(db, "pedro_prod")
    settings_repo = SettingsRepository(db, "pedro_prod")
    owner_repo = OwnerProfileRepository(db, "pedro_prod")
    memories_repo = MemoriesRepository(db, "pedro_prod")
    events_repo = ConversationEventsRepository(db, "pedro_prod")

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
    report_service = _ReportProxy(tx_repo, budget_service, goal_service)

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

    registry = build_default_registry(
        transactions_service=tx_service,
        budgets_service=budget_service,
        goals_service=goal_service,
        settings_service=settings_repo,
        report_service=report_service,
        accounts_service=accounts_service,
        owner_profile_repo=owner_repo,
    )
    context_loader = ContextLoader(
        owner_repo=owner_repo,
        settings_repo=settings_repo,
        budgets_service=budget_service,
        goals_service=goal_service,
        memories_repo=memories_repo,
    )

    llm = StubLLM(
        scripted=[
            _router_pick("get_budget_status", {"category": "food"}),
            "you have a budget",
        ]
    )
    router = ToolRouter(llm, registry, live_data_provider=None)
    orch = Orchestrator(
        context_loader=context_loader,
        tools=registry,
        memory=Memory(memories_repo),
        event_logger=EventLogger(events_repo),
        router=router,
        llm=llm,
    )

    asyncio.run(orch.handle("how is my food budget?"))
    reply_call = next(
        c for c in llm.calls if c["kwargs"].get("temperature", 0.7) > 0.3
    )
    user_msg = reply_call["messages"][1]["content"]
    assert "Active budgets" not in user_msg
    assert "Tool result" in user_msg


def test_owner_name_in_prompt_comes_from_owner_profile() -> None:
    db = StubDatabases()
    _seed(db)
    owner_repo = OwnerProfileRepository(db, "pedro_prod")
    asyncio.run(
        owner_repo.get_or_create(
            {
                "telegramUserId": "owner",
                "telegramChatId": "owner",
                "displayName": "Kepha",
            }
        )
    )
    llm = StubLLM(scripted=[_router_no_tool(), "yo"])
    orch, _ = _build_orchestrator(db, llm=llm)
    asyncio.run(orch.handle("hello"))
    reply_call = next(
        c for c in llm.calls if c["kwargs"].get("temperature", 0.7) > 0.3
    )
    assert "The owner's name is Kepha." in reply_call["messages"][0]["content"]


def test_llm_strictly_uses_provided_numbers() -> None:
    """The system prompt forbids inventing numbers."""
    sys_prompt = build_personality_system_prompt(
        tone="bro", roast_level=3, roast_enabled=True
    )
    assert "Never invent or recompute numbers" in sys_prompt
    assert "If the data says a budget is at 40%, say 40%" in sys_prompt


def test_orchestrator_runs_memory_extractor_per_turn() -> None:
    db = StubDatabases()
    _seed(db)
    cats = CategoriesService(CategoriesRepository(db, "pedro_prod"))
    tx_repo = TransactionsRepository(db, "pedro_prod")
    account_repo = AccountsRepository(db, "pedro_prod")
    budget_repo = BudgetsRepository(db, "pedro_prod")
    correction_repo = CorrectionRulesRepository(db, "pedro_prod")
    goal_repo = GoalsRepository(db, "pedro_prod")
    settings_repo = SettingsRepository(db, "pedro_prod")
    owner_repo = OwnerProfileRepository(db, "pedro_prod")
    memories_repo = MemoriesRepository(db, "pedro_prod")
    events_repo = ConversationEventsRepository(db, "pedro_prod")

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
    report_service = _ReportProxy(tx_repo, budget_service, goal_service)
    registry = build_default_registry(
        transactions_service=tx_service,
        budgets_service=budget_service,
        goals_service=goal_service,
        settings_service=settings_repo,
        report_service=report_service,
        accounts_service=accounts_service,
        owner_profile_repo=owner_repo,
    )
    context_loader = ContextLoader(
        owner_repo=owner_repo,
        settings_repo=settings_repo,
        budgets_service=budget_service,
        goals_service=goal_service,
        memories_repo=memories_repo,
    )

    from pedro.app.agent.embedding import EmbeddingClient
    from pedro.app.agent.memory_extractor import MemoryExtractor
    from pedro.app.agent.memory_store import InMemoryMemoryStore

    embedder = EmbeddingClient(StubLLM(), model="fake", dim=4)
    store = InMemoryMemoryStore(embedding=embedder)
    extractor = MemoryExtractor(StubLLM(), store)

    router_llm = StubLLM(scripted=[_router_no_tool()])
    router = ToolRouter(router_llm, registry, live_data_provider=None)
    orch = Orchestrator(
        context_loader=context_loader,
        tools=registry,
        memory=Memory(store=store),
        event_logger=EventLogger(events_repo),
        router=router,
        llm=None,
        memory_extractor=extractor,
    )

    async def run() -> None:
        import json as _json

        from pedro.app.agent.llm import StubLLM as _Stub

        extractor._llm = _Stub(  # type: ignore[attr-defined]
            scripted=[
                _json.dumps(
                    {
                        "memories": [
                            {
                                "kind": "preference",
                                "content": "loves pour-over",
                                "importance": 4,
                            }
                        ]
                    }
                )
            ]
        )
        resp = await orch.handle("I love pour-over coffee, bro")
        assert resp.intent == Intent.BESTIE_CHAT
        items = await store.recent(limit=10)
        facts = [i for i in items if i.kind == "preference"]
        turns = [i for i in items if i.kind == "turn"]
        assert len(facts) == 1
        assert facts[0].content == "loves pour-over"
        assert len(turns) >= 1

    asyncio.run(run())
