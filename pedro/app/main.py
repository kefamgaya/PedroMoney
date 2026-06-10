import asyncio
from contextlib import asynccontextmanager

from aiogram import Bot, Dispatcher
from fastapi import FastAPI

from pedro.app.agent.container import build_llm, get_orchestrator
from pedro.app.agent.memory_bootstrap import ensure_collection
from pedro.app.agent.qdrant_client import build_qdrant_client, normalize_qdrant_url
from pedro.app.config import get_settings
from pedro.app.logging_config import configure_logging, get_logger
from pedro.app.telegram.handlers import router as handlers_router
from pedro.app.telegram.sender import build_bot
from pedro.app.telegram.webhook import router as webhook_router
from pedro.app.telegram.webhook_keeper import expected_webhook_url, run_webhook_keeper

configure_logging()
log = get_logger("pedro.main")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    bot: Bot = build_bot(settings)
    dispatcher = Dispatcher()
    dispatcher.include_router(handlers_router)

    app.state.bot = bot
    app.state.dispatcher = dispatcher

    llm = build_llm()
    orchestrator = get_orchestrator()
    app.state.llm = llm
    app.state.orchestrator = orchestrator

    if settings.qdrant_url:
        try:
            qc = build_qdrant_client(settings)
            created = ensure_collection(
                qc,
                collection_name=settings.qdrant_collection,
                dim=settings.embedding_dim,
            )
            log.info(
                "qdrant.bootstrap_ok",
                url=normalize_qdrant_url(settings.qdrant_url),
                collection=settings.qdrant_collection,
                created=created,
            )
        except Exception as exc:
            log.warning(
                "qdrant.bootstrap_failed",
                url=settings.qdrant_url,
                error_type=type(exc).__name__,
                error=str(exc),
            )

    from pedro.app.agent.container import build_scheduler_engine

    scheduler = build_scheduler_engine(
        bot=bot, owner_chat_id=settings.pedro_owner_chat_id, tick_seconds=60
    )
    scheduler.start()
    app.state.scheduler = scheduler

    # Auto-register the Telegram webhook and keep re-asserting it so a
    # fresh deploy (or a Telegram-side drop) heals without manual setWebhook.
    webhook_url = expected_webhook_url(settings)
    keeper_stop = asyncio.Event()
    keeper_task: asyncio.Task | None = None
    if webhook_url:
        keeper_task = asyncio.create_task(
            run_webhook_keeper(
                bot,
                url=webhook_url,
                secret=settings.telegram_webhook_secret,
                interval_seconds=settings.webhook_check_interval_seconds,
                stop_event=keeper_stop,
            ),
            name="pedro-webhook-keeper",
        )
        log.info(
            "webhook.keeper_started",
            url=webhook_url,
            interval_seconds=settings.webhook_check_interval_seconds,
        )
    else:
        log.warning(
            "webhook.keeper_disabled",
            reason="no TELEGRAM_WEBHOOK_URL or COOLIFY_URL configured",
        )

    log.info(
        "pedro_started",
        env=settings.app_env,
        owner_chat_id=settings.pedro_owner_chat_id,
        llm_enabled=llm is not None,
        llm_model=settings.llm_model if llm else None,
        qdrant_enabled=bool(settings.qdrant_url),
        scheduler_enabled=True,
    )
    try:
        yield
    finally:
        if keeper_task is not None:
            keeper_stop.set()
            try:
                await asyncio.wait_for(keeper_task, timeout=5.0)
            except (TimeoutError, asyncio.CancelledError):
                keeper_task.cancel()
        try:
            await scheduler.stop()
        except Exception as exc:
            log.warning("scheduler.stop_failed", error=str(exc))
        if llm is not None:
            await llm.close()
        await bot.session.close()
        log.info("pedro_stopped")


def create_app() -> FastAPI:
    app = FastAPI(title="Pedro", lifespan=lifespan)
    app.include_router(webhook_router)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
