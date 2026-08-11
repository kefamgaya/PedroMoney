"""Wires the orchestrator with its real dependencies.

The bot entry point and the Telegram handlers both call `get_orchestrator()`
to obtain a singleton. The orchestrator is created lazily so that tests can
override modules (e.g. swap in StubLLM) before the first call.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pedro.app.agent.context import ContextLoader, EventLogger, Memory
from pedro.app.agent.embedding import EmbeddingClient
from pedro.app.agent.llm import LLMClient
from pedro.app.agent.memory_extractor import MemoryExtractor
from pedro.app.agent.memory_store import InMemoryMemoryStore, MemoryStore, QdrantMemoryStore
from pedro.app.agent.orchestrator import Orchestrator
from pedro.app.agent.qdrant_client import build_qdrant_client, normalize_qdrant_url
from pedro.app.agent.tool_router import ToolRouter
from pedro.app.agent.tools import build_default_registry
from pedro.app.appwrite.client import get_databases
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
    ScheduledMessagesRepository,
    SettingsRepository,
    TransactionsRepository,
)
from pedro.app.config import get_settings
from pedro.app.finance.budgets import BudgetsService
from pedro.app.finance.accounts import AccountsService
from pedro.app.finance.categories import CategoriesService
from pedro.app.finance.correction_rules import CorrectionRulesService
from pedro.app.finance.goals import GoalsService
from pedro.app.finance.reports import weekly_summary
from pedro.app.finance.recurring_payments import RecurringPaymentsService
from pedro.app.finance.transactions import TransactionsService
from pedro.app.logging_config import get_logger

if TYPE_CHECKING:
    from pedro.app.scheduler.engine import SchedulerEngine

log = get_logger("pedro.container")


class _WeeklyReportProxy:
    def __init__(
        self, tx_repo, budget_service, goal_service, *, accounts_repo=None, recurring_repo=None
    ) -> None:
        self._tx = tx_repo
        self._b = budget_service
        self._g = goal_service
        self._accounts_repo = accounts_repo
        self._recurring_repo = recurring_repo

    async def weekly_summary(self) -> dict:
        return await weekly_summary(
            self._tx, self._b, self._g, accounts_repo=self._accounts_repo
        )

    async def period_summary(
        self,
        *,
        period: str | None = None,
        days: int | None = None,
        start_date=None,
        end_date=None,
        today=None,
    ) -> dict:
        from pedro.app.finance.reports import period_summary

        return await period_summary(
            self._tx,
            self._b,
            self._g,
            period=period,
            days=days,
            start_date=start_date,
            end_date=end_date,
            today=today,
            accounts_repo=self._accounts_repo,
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
        from pedro.app.finance.reports import compare_periods

        return await compare_periods(
            self._tx,
            self._b,
            self._g,
            period=period,
            days=days,
            start_date=start_date,
            end_date=end_date,
            today=today,
            accounts_repo=self._accounts_repo,
        )

    async def spending_anomalies(
        self,
        *,
        days: int = 7,
        lookback_days: int = 30,
        min_amount: int = 10000,
        today=None,
    ) -> dict:
        from pedro.app.finance.reports import spending_anomalies

        return await spending_anomalies(
            self._tx,
            self._b,
            self._g,
            days=days,
            lookback_days=lookback_days,
            min_amount=min_amount,
            today=today,
        )

    async def cashflow_forecast(
        self,
        *,
        days: int = 30,
        today=None,
    ) -> dict:
        from pedro.app.finance.reports import cashflow_forecast

        return await cashflow_forecast(
            self._tx,
            self._b,
            self._g,
            days=days,
            today=today,
            accounts_repo=self._accounts_repo,
            recurring_repo=self._recurring_repo,
        )


_orchestrator: Orchestrator | None = None
_llm: LLMClient | None = None
_memory_store: MemoryStore | None = None
_memory_extractor: MemoryExtractor | None = None
_scheduler_engine: "SchedulerEngine | None" = None


def build_llm() -> LLMClient | None:
    global _llm
    if _llm is not None:
        return _llm
    settings = get_settings()
    if not settings.llm_api_key:
        return None
    _llm = LLMClient(
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        timeout=settings.llm_timeout,
    )
    return _llm


def build_memory_store(llm: LLMClient | None) -> MemoryStore:
    global _memory_store
    if _memory_store is not None:
        return _memory_store
    settings = get_settings()
    if not settings.qdrant_url:
        log.info("memory_store.in_memory_fallback")
        _memory_store = InMemoryMemoryStore(embedding=None)
        return _memory_store
    try:
        client = build_qdrant_client(settings)
        if settings.embedding_base_url:
            embed_backend = LLMClient(
                api_key=settings.embedding_api_key or settings.llm_api_key,
                base_url=settings.embedding_base_url,
                model=settings.embedding_model,
                timeout=settings.llm_timeout,
            )
        else:
            embed_backend = llm
        embedder = EmbeddingClient(
            embed_backend or _StubBackend(),
            model=settings.embedding_model,
            dim=settings.embedding_dim,
        )
        _memory_store = QdrantMemoryStore(
            client, collection_name=settings.qdrant_collection, embedding=embedder
        )
        log.info("memory_store.qdrant_ready", url=normalize_qdrant_url(settings.qdrant_url))
        return _memory_store
    except Exception as exc:
        log.warning("memory_store.qdrant_init_failed", error=str(exc))
        _memory_store = InMemoryMemoryStore(embedding=None)
        return _memory_store


def build_memory_extractor(
    llm: LLMClient | None, store: MemoryStore, *, chat_id: str = "owner"
) -> MemoryExtractor | None:
    global _memory_extractor
    if _memory_extractor is not None:
        return _memory_extractor
    if llm is None:
        return None
    _memory_extractor = MemoryExtractor(llm, store, chat_id=chat_id)
    return _memory_extractor


def build_orchestrator(llm: LLMClient | None = None) -> Orchestrator:
    settings = get_settings()
    db = get_databases()
    db_id = settings.appwrite_database_id
    chat_id = str(settings.pedro_owner_chat_id)

    cats = CategoriesService(CategoriesRepository(db, db_id))
    tx_repo = TransactionsRepository(db, db_id)
    budget_repo = BudgetsRepository(db, db_id)
    goal_repo = GoalsRepository(db, db_id)
    account_repo = AccountsRepository(db, db_id)
    correction_repo = CorrectionRulesRepository(db, db_id)
    rp_repo = RecurringPaymentsRepository(db, db_id)
    settings_repo = SettingsRepository(db, db_id)
    owner_repo = OwnerProfileRepository(db, db_id)
    memories_repo = MemoriesRepository(db, db_id)
    events_repo = ConversationEventsRepository(db, db_id)

    accounts_service = AccountsService(account_repo, tx_repo, db_id)
    correction_rules_service = CorrectionRulesService(correction_repo)
    tx_service = TransactionsService(
        tx_repo,
        cats,
        db_id,
        accounts_service=accounts_service,
        correction_rules_service=correction_rules_service,
    )
    budget_service = BudgetsService(budget_repo, tx_repo, cats, db_id)
    goal_service = GoalsService(goal_repo, db_id)
    rp_service = RecurringPaymentsService(
        rp_repo, tx_repo, cats, db_id, transactions_service=tx_service
    )
    report_service = _WeeklyReportProxy(
        tx_repo,
        budget_service,
        goal_service,
        accounts_repo=account_repo,
        recurring_repo=rp_repo,
    )

    if llm is None:
        llm = build_llm()

    memory_store = build_memory_store(llm)
    # One memory facade for both the remember_fact tool and recall — facts
    # written without the vector store would never be found by recall.
    memory = Memory(repo=memories_repo, store=memory_store, chat_id=chat_id)
    registry = build_default_registry(
        transactions_service=tx_service,
        budgets_service=budget_service,
        goals_service=goal_service,
        settings_service=settings_repo,
        report_service=report_service,
        accounts_service=accounts_service,
        owner_profile_repo=owner_repo,
        owner_chat_id=chat_id,
        recurring_payments_service=rp_service,
        correction_rules_service=correction_rules_service,
        categories_service=cats,
        memory=memory,
    )

    event_logger = EventLogger(events_repo)
    extractor = build_memory_extractor(llm, memory_store, chat_id=chat_id)

    context_loader = ContextLoader(
        owner_repo=owner_repo,
        settings_repo=settings_repo,
        budgets_service=budget_service,
        goals_service=goal_service,
        memories_repo=memories_repo,
        memory=memory,
        chat_id=chat_id,
    )

    async def _live_data() -> str:
        from pedro.app.agent.schema_provider import build_live_data_summary

        return await build_live_data_summary(db, db_id)

    router = ToolRouter(llm, registry, live_data_provider=_live_data)

    return Orchestrator(
        context_loader=context_loader,
        tools=registry,
        memory=memory,
        event_logger=event_logger,
        router=router,
        llm=llm,
        memory_extractor=extractor,
    )


def get_orchestrator() -> Orchestrator:
    global _orchestrator
    if _orchestrator is None:
        _orchestrator = build_orchestrator()
    return _orchestrator


def get_memory_store() -> MemoryStore | None:
    return _memory_store


def get_memory_extractor() -> MemoryExtractor | None:
    return _memory_extractor


def reset_orchestrator() -> None:
    """Clear the cached orchestrator. Used by tests that swap dependencies."""
    global _orchestrator, _llm, _memory_store, _memory_extractor, _scheduler_engine
    _orchestrator = None
    _llm = None
    _memory_store = None
    _memory_extractor = None
    _scheduler_engine = None


class _StubBackend:
    """Stand-in embedder used when Qdrant is configured but no LLM is."""

    async def embeddings(self, texts, *, model=None):
        dim = 1536
        return [[0.0] * dim for _ in texts]


def build_scheduler_engine(
    *, bot, owner_chat_id: int, tick_seconds: int = 60
):
    """Build (or return cached) scheduler engine + dispatcher."""
    global _scheduler_engine
    if _scheduler_engine is not None:
        return _scheduler_engine
    from pedro.app.appwrite.repositories import SettingsRepository
    from pedro.app.finance.budgets import BudgetsService
    from pedro.app.finance.categories import CategoriesService
    from pedro.app.finance.goals import GoalsService
    from pedro.app.scheduler.dispatcher import MessageDispatcher
    from pedro.app.scheduler.engine import SchedulerEngine
    from pedro.app.scheduler.runner import ProactivePlanRunner

    settings = get_settings()
    db = get_databases()
    db_id = settings.appwrite_database_id
    repo = ScheduledMessagesRepository(db, db_id)
    settings_repo = SettingsRepository(db, db_id)
    llm = build_llm()

    cats = CategoriesService(CategoriesRepository(db, db_id))
    tx_repo = TransactionsRepository(db, db_id)
    budget_repo = BudgetsRepository(db, db_id)
    goal_repo = GoalsRepository(db, db_id)
    owner_repo = OwnerProfileRepository(db, db_id)
    memories_repo = MemoriesRepository(db, db_id)
    events_repo = ConversationEventsRepository(db, db_id)
    budget_service = BudgetsService(budget_repo, tx_repo, cats, db_id)
    goal_service = GoalsService(goal_repo, db_id)

    plan_runner = ProactivePlanRunner(
        scheduled_repo=repo,
        owner_repo=owner_repo,
        settings_repo=settings_repo,
        budgets_service=budget_service,
        goals_service=goal_service,
        tx_repo=tx_repo,
        memories_repo=memories_repo,
        events_repo=events_repo,
    )

    async def _settings_provider() -> dict[str, Any]:
        """Owner settings + timezone for dispatch-time decisions
        (quiet hours, tone)."""
        merged: dict[str, Any] = {}
        try:
            merged.update(await settings_repo.get_default() or {})
        except Exception as exc:
            log.warning("scheduler.settings_load_failed", error=str(exc))
        try:
            owner = await owner_repo.get_by_chat_id(str(owner_chat_id))
            if owner and owner.get("timezone"):
                merged["owner"] = {"timezone": owner["timezone"]}
        except Exception as exc:
            log.warning("scheduler.owner_load_failed", error=str(exc))
        return merged

    dispatcher = MessageDispatcher(
        bot=bot,
        repo=repo,
        chat_id=owner_chat_id,
        llm=llm,
        settings_provider=_settings_provider,
    )
    _scheduler_engine = SchedulerEngine(
        repo=repo,
        dispatcher=dispatcher,
        tick_seconds=tick_seconds,
        plan_runner=plan_runner,
    )
    return _scheduler_engine


def get_scheduler_engine():
    return _scheduler_engine


def build_proactive_plan_runner():
    """Standalone builder for the proactive plan runner (used in tests)."""
    from pedro.app.finance.budgets import BudgetsService
    from pedro.app.finance.categories import CategoriesService
    from pedro.app.finance.goals import GoalsService
    from pedro.app.scheduler.runner import ProactivePlanRunner

    settings = get_settings()
    db = get_databases()
    db_id = settings.appwrite_database_id
    cats = CategoriesService(CategoriesRepository(db, db_id))
    tx_repo = TransactionsRepository(db, db_id)
    return ProactivePlanRunner(
        scheduled_repo=ScheduledMessagesRepository(db, db_id),
        owner_repo=OwnerProfileRepository(db, db_id),
        settings_repo=SettingsRepository(db, db_id),
        budgets_service=BudgetsService(
            BudgetsRepository(db, db_id), tx_repo, cats, db_id
        ),
        goals_service=GoalsService(GoalsRepository(db, db_id), db_id),
        tx_repo=tx_repo,
        memories_repo=MemoriesRepository(db, db_id),
        events_repo=ConversationEventsRepository(db, db_id),
    )
