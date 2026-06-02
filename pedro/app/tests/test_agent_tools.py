import asyncio
import os
from datetime import date

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

import pytest
from pydantic import ValidationError

from pedro.app.agent.tools import (
    AddTransactionInput,
    CreateGoalInput,
    GetBudgetStatusInput,
    GetGoalStatusInput,
    GetWeeklySummaryInput,
    Tool,
    ToolRegistry,
    UpdateSettingsInput,
)


def test_add_transaction_input_validation() -> None:
    p = AddTransactionInput(
        type="expense",
        amount=1000,
        category="food",
        date=date(2026, 6, 1),
    )
    assert p.currency == "TZS"
    with pytest.raises(ValidationError):
        AddTransactionInput(
            type="invalid",
            amount=1000,
            category="food",
            date=date(2026, 6, 1),
        )
    with pytest.raises(ValidationError):
        AddTransactionInput(
            type="expense",
            amount=0,
            category="food",
            date=date(2026, 6, 1),
        )


def test_create_goal_input_validation() -> None:
    p = CreateGoalInput(name="MacBook", target_amount=3_000_000)
    assert p.priority == "medium"
    with pytest.raises(ValidationError):
        CreateGoalInput(name="x", target_amount=0)


def test_update_settings_input_validation() -> None:
    p = UpdateSettingsInput(roast_level=5, tone="bestie")
    assert p.roast_enabled is None
    with pytest.raises(ValidationError):
        UpdateSettingsInput(tone="invalid")
    with pytest.raises(ValidationError):
        UpdateSettingsInput(roast_level=10)


def test_registry_register_and_call() -> None:
    reg = ToolRegistry()

    async def handler(payload: GetWeeklySummaryInput) -> dict:
        return {"ok": True, "input": payload.model_dump()}

    tool = Tool(
        name="get_weekly_summary",
        description="weekly",
        input_model=GetWeeklySummaryInput,
        handler=handler,
    )
    reg.register(tool)
    assert "get_weekly_summary" in reg.names()
    result = asyncio.run(reg.call("get_weekly_summary", {}))
    assert result["ok"] is True


def test_registry_rejects_bad_payload() -> None:
    reg = ToolRegistry()

    async def handler(payload: GetBudgetStatusInput) -> dict:
        return {}

    reg.register(
        Tool(
            name="get_budget_status",
            description="budget",
            input_model=GetBudgetStatusInput,
            handler=handler,
        )
    )
    with pytest.raises(ValidationError):
        asyncio.run(reg.call("get_budget_status", {"unknown_field": "boom"}))


def test_registry_schemas_for_llm() -> None:
    reg = ToolRegistry()

    async def handler_a(p: AddTransactionInput) -> dict:
        return {}

    async def handler_b(p: GetGoalStatusInput) -> dict:
        return {}

    reg.register(Tool("add_transaction", "log a tx", AddTransactionInput, handler_a))
    reg.register(Tool("get_goal_status", "goal info", GetGoalStatusInput, handler_b))
    schemas = reg.schemas()
    assert len(schemas) == 2
    names = {s["name"] for s in schemas}
    assert names == {"add_transaction", "get_goal_status"}
    for s in schemas:
        assert "input" in s
        assert "description" in s
