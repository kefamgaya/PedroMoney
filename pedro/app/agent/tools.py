from dataclasses import dataclass
from datetime import datetime
from typing import Any, Awaitable, Callable

from pydantic import BaseModel, ConfigDict, Field


class AddTransactionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str = Field(pattern="^(expense|income|transfer|adjustment)$")
    amount: int = Field(gt=0)
    category: str = Field(min_length=1, max_length=64)
    currency: str = Field(default="TZS", min_length=1, max_length=8)
    date: datetime
    merchant: str | None = Field(default=None, max_length=128)
    notes: str | None = Field(default=None, max_length=1024)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    raw_text: str | None = Field(default=None, max_length=2048)
    idempotency_key: str | None = Field(default=None, max_length=64)


class GetBudgetStatusInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str | None = None


class GetGoalStatusInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None


class GetWeeklySummaryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GetPeriodSummaryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period: str = Field(pattern="^(day|week|month)$")


class CreateGoalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    target_amount: int = Field(gt=0)
    deadline: datetime | None = None
    priority: str = Field(default="medium", pattern="^(low|medium|high)$")
    currency: str = Field(default="TZS", min_length=1, max_length=8)


class UpdateSettingsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    roast_enabled: bool | None = None
    roast_level: int | None = Field(default=None, ge=1, le=5)
    proactive_messages: bool | None = None
    tone: str | None = Field(default=None, pattern="^(gentle|bro|roast)$")


class DeleteTransactionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(min_length=1, max_length=128)


class DeleteGoalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal_id: str = Field(min_length=1, max_length=128)


@dataclass
class Tool:
    name: str
    description: str
    input_model: type[BaseModel]
    handler: Callable[[BaseModel], Awaitable[dict[str, Any]]]


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool:
        return self._tools[name]

    def names(self) -> list[str]:
        return list(self._tools.keys())

    def schemas(self) -> list[dict[str, Any]]:
        return [
            {
                "name": t.name,
                "description": t.description,
                "input": t.input_model.model_json_schema(),
            }
            for t in self._tools.values()
        ]

    async def call(self, name: str, payload: dict[str, Any]) -> dict[str, Any]:
        tool = self._tools[name]
        validated = tool.input_model.model_validate(payload)
        return await tool.handler(validated)


def build_default_registry(
    transactions_service,
    budgets_service,
    goals_service,
    settings_service,
    report_service,
) -> ToolRegistry:
    registry = ToolRegistry()

    async def add_transaction(payload: AddTransactionInput) -> dict:
        from pedro.app.finance.schemas import TransactionCreate, TransactionSource, TransactionType

        return await transactions_service.add(
            TransactionCreate(
                type=TransactionType(payload.type),
                amount=payload.amount,
                category=payload.category,
                currency=payload.currency,
                date=payload.date,
                merchant=payload.merchant,
                notes=payload.notes,
                source=TransactionSource.TELEGRAM_TEXT,
                raw_text=payload.raw_text,
                confidence=payload.confidence,
                idempotency_key=payload.idempotency_key,
            )
        )

    async def get_budget_status(payload: GetBudgetStatusInput) -> dict:
        statuses = await budgets_service.get_statuses_for_active()
        if payload.category:
            statuses = [s for s in statuses if s["budget"].get("categoryId") == payload.category]
        return {"statuses": statuses}

    async def get_goal_status(payload: GetGoalStatusInput) -> dict:
        statuses = await goals_service.get_statuses_for_active()
        if payload.name:
            lowered = payload.name.lower()
            statuses = [s for s in statuses if lowered in s["goal"].get("name", "").lower()]
        return {"statuses": statuses}

    async def get_weekly_summary(_: GetWeeklySummaryInput) -> dict:
        return await report_service.weekly_summary()

    async def get_period_summary(payload: GetPeriodSummaryInput) -> dict:
        return await report_service.period_summary(period=payload.period)

    async def create_goal(payload: CreateGoalInput) -> dict:
        from pedro.app.finance.schemas import GoalCreate, GoalPriority

        return await goals_service.create(
            GoalCreate(
                name=payload.name,
                target_amount=payload.target_amount,
                deadline=payload.deadline.date() if payload.deadline else None,
                priority=GoalPriority(payload.priority),
                currency=payload.currency,
            )
        )

    async def update_settings(payload: UpdateSettingsInput) -> dict:
        existing = await settings_service.get_default() or {}
        merged = {**existing}
        if payload.roast_enabled is not None:
            merged["roastEnabled"] = payload.roast_enabled
        if payload.roast_level is not None:
            merged["roastLevel"] = payload.roast_level
        if payload.proactive_messages is not None:
            merged["proactiveMessages"] = payload.proactive_messages
        if payload.tone is not None:
            merged["tone"] = payload.tone
        return await settings_service.upsert_default(merged)

    async def delete_transaction(payload: DeleteTransactionInput) -> dict:
        existing = await transactions_service.get(payload.document_id)
        await transactions_service.delete(payload.document_id)
        return existing

    async def delete_goal(payload: DeleteGoalInput) -> dict:
        return await goals_service.delete(payload.goal_id)

    registry.register(
        Tool(
            name="add_transaction",
            description="Log an expense, income, transfer, or adjustment.",
            input_model=AddTransactionInput,
            handler=add_transaction,
        )
    )
    registry.register(
        Tool(
            name="get_budget_status",
            description="Get budget spent/remaining for active budgets, optionally filtered by category.",
            input_model=GetBudgetStatusInput,
            handler=get_budget_status,
        )
    )
    registry.register(
        Tool(
            name="get_goal_status",
            description="Get progress and required daily pace for active savings goals.",
            input_model=GetGoalStatusInput,
            handler=get_goal_status,
        )
    )
    registry.register(
        Tool(
            name="get_weekly_summary",
            description="Aggregate this week's spending, income, top categories, budget and goal statuses.",
            input_model=GetWeeklySummaryInput,
            handler=get_weekly_summary,
        )
    )
    registry.register(
        Tool(
            name="get_period_summary",
            description="Aggregate spending and income for a day, week, or month.",
            input_model=GetPeriodSummaryInput,
            handler=get_period_summary,
        )
    )
    registry.register(
        Tool(
            name="create_goal",
            description="Create a new savings goal.",
            input_model=CreateGoalInput,
            handler=create_goal,
        )
    )
    registry.register(
        Tool(
            name="update_settings",
            description="Update tone, roast level, or proactive message preferences.",
            input_model=UpdateSettingsInput,
            handler=update_settings,
        )
    )
    registry.register(
        Tool(
            name="delete_transaction",
            description="Delete one transaction by document id.",
            input_model=DeleteTransactionInput,
            handler=delete_transaction,
        )
    )
    registry.register(
        Tool(
            name="delete_goal",
            description="Delete one goal by document id.",
            input_model=DeleteGoalInput,
            handler=delete_goal,
        )
    )

    return registry
