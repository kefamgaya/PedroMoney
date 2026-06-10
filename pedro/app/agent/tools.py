from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Awaitable, Callable

from pydantic import BaseModel, ConfigDict, Field, model_validator


class AddTransactionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str = Field(pattern="^(expense|income|transfer|adjustment)$")
    amount: int = Field(gt=0)
    account_id: str | None = Field(default=None, min_length=1, max_length=64)
    destination_account_id: str | None = Field(default=None, min_length=1, max_length=64)
    category: str = Field(min_length=1, max_length=64)
    currency: str = Field(default="TZS", min_length=1, max_length=8)
    date: datetime
    merchant: str | None = Field(default=None, max_length=128)
    notes: str | None = Field(default=None, max_length=1024)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    raw_text: str | None = Field(default=None, max_length=2048)
    idempotency_key: str | None = Field(default=None, max_length=64)


class AddBudgetInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    category: str = Field(default="other_expense", min_length=1, max_length=64)
    amount: int = Field(gt=0)
    currency: str = Field(default="TZS", min_length=1, max_length=8)
    period: str = Field(default="monthly", pattern="^(weekly|monthly|custom)$")
    period_start: str | None = None
    period_end: str | None = None


class GetBudgetStatusInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str | None = None


class UpdateGoalProgressInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal_id: str = Field(min_length=1, max_length=128)
    current_amount: int = Field(ge=0)


class RememberFactInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=4096)
    importance: int = Field(default=3, ge=1, le=10)


class CreateCategoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=128)
    kind: str = Field(default="expense", pattern="^(expense|income)$")


class ListCategoriesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DeleteBudgetInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    budget_id: str = Field(min_length=1, max_length=128)


class UpdateBudgetInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    budget_id: str = Field(min_length=1, max_length=128)
    name: str | None = Field(default=None, min_length=1, max_length=128)
    amount: int | None = Field(default=None, gt=0)


class DeleteAccountInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: str = Field(min_length=1, max_length=128)


class ListCorrectionRulesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DeleteCorrectionRuleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule_id: str = Field(min_length=1, max_length=128)


class UpdateRecurringPaymentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(min_length=1, max_length=128)
    name: str | None = Field(default=None, min_length=1, max_length=128)
    amount: int | None = Field(default=None, gt=0)
    category: str | None = Field(default=None, min_length=1, max_length=64)
    merchant: str | None = Field(default=None, max_length=128)
    billing_cycle: str | None = Field(
        default=None,
        pattern="^(daily|weekly|biweekly|monthly|quarterly|yearly)$",
    )
    interval_count: int | None = Field(default=None, ge=1, le=365)
    status: str | None = Field(default=None, pattern="^(active|paused|cancelled)$")


class GetGoalStatusInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None


class GetWeeklySummaryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GetSpendingAnomaliesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days: int = Field(default=7, ge=1, le=90)
    lookback_days: int = Field(default=30, ge=7, le=365)
    min_amount: int = Field(default=10000, ge=0)


class GetPeriodSummaryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period: str | None = Field(default=None, pattern="^(day|week|month)$")
    days: int | None = Field(default=None, ge=1, le=365)
    start_date: datetime | None = None
    end_date: datetime | None = None

    @model_validator(mode="after")
    def validate_window(self):
        has_range = self.start_date is not None or self.end_date is not None
        choices = int(self.period is not None) + int(self.days is not None) + int(has_range)
        if choices != 1:
            raise ValueError("Provide exactly one of period, days, or start_date/end_date")
        if has_range and (self.start_date is None or self.end_date is None):
            raise ValueError("Both start_date and end_date are required for a custom range")
        if self.start_date is not None and self.end_date is not None and self.end_date < self.start_date:
            raise ValueError("end_date must be on or after start_date")
        return self


class ComparePeriodSummaryInput(GetPeriodSummaryInput):
    pass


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
    checkin_frequency: str | None = Field(default=None, pattern="^(low|medium|high)$")
    max_proactive_per_day: int | None = Field(default=None, ge=1, le=20)


class DeleteTransactionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(min_length=1, max_length=128)


class DeleteGoalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal_id: str = Field(min_length=1, max_length=128)


class FindTransactionsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: int | None = Field(default=None, gt=0)
    category: str | None = Field(default=None, min_length=1, max_length=64)
    tx_type: str | None = Field(default=None, pattern="^(expense|income|transfer|adjustment)$")
    merchant: str | None = Field(default=None, max_length=128)
    start_date: datetime | None = None
    end_date: datetime | None = None
    limit: int = Field(default=5, ge=1, le=20)


class UpdateTransactionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(min_length=1, max_length=128)
    type: str | None = Field(default=None, pattern="^(expense|income|transfer|adjustment)$")
    amount: int | None = Field(default=None, gt=0)
    account_id: str | None = Field(default=None, min_length=1, max_length=64)
    destination_account_id: str | None = Field(default=None, min_length=1, max_length=64)
    category: str | None = Field(default=None, min_length=1, max_length=64)
    merchant: str | None = Field(default=None, max_length=128)
    date: datetime | None = None
    notes: str | None = Field(default=None, max_length=1024)


class AddRecurringPaymentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    type: str = Field(pattern="^(expense|income)$")
    amount: int = Field(gt=0)
    currency: str = Field(default="TZS", min_length=1, max_length=8)
    account_id: str | None = Field(default=None, min_length=1, max_length=64)
    category: str = Field(default="other_expense", min_length=1, max_length=64)
    merchant: str | None = Field(default=None, max_length=128)
    billing_cycle: str = Field(
        default="monthly",
        pattern="^(daily|weekly|biweekly|monthly|quarterly|yearly)$",
    )
    interval_count: int = Field(default=1, ge=1, le=365)
    start_date: datetime | None = None
    next_due_date: datetime | None = None
    auto_create_transaction: bool = True
    notes: str | None = Field(default=None, max_length=1024)


class ListRecurringPaymentsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str | None = Field(default="active", pattern="^(active|paused|cancelled)$")
    limit: int = Field(default=20, ge=1, le=100)


class MarkRecurringPaidInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(min_length=1, max_length=128)
    paid_date: datetime | None = None
    create_transaction: bool = True
    notes: str | None = Field(default=None, max_length=1024)


class DeleteRecurringPaymentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(min_length=1, max_length=128)


class UpdateOwnerProfileInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str = Field(min_length=1, max_length=128)


class CreateAccountInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    account_type: str = Field(pattern="^(cash|bank|mobile_money|wallet|credit|savings)$")
    currency: str = Field(default="TZS", min_length=1, max_length=8)
    opening_balance: int = 0
    is_default: bool = False


class ListAccountsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GetAccountBalancesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    as_of_date: datetime | None = None


class ReconcileAccountInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: str = Field(min_length=1, max_length=128)
    actual_balance: int


class GetCashflowForecastInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days: int = Field(default=30, ge=1, le=180)


class AccountChoiceNeeded(Exception):
    """Raised when a transaction needs an account the owner must pick.

    The orchestrator catches this, shows the candidates as a numbered
    list, and re-runs the tool with the chosen account filled in.
    """

    def __init__(
        self,
        *,
        field: str,
        candidates: list[dict[str, Any]],
        question: str,
    ) -> None:
        super().__init__(question)
        self.field = field
        self.candidates = candidates
        self.question = question


def _match_account(ref: str, accounts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Resolve an account reference (document id or name) to candidates.

    Exact id wins, then exact name (case-insensitive), then unique
    substring of the name.
    """
    by_id = [a for a in accounts if a.get("$id") == ref]
    if by_id:
        return by_id
    lowered = ref.strip().lower()
    exact = [a for a in accounts if str(a.get("name", "")).strip().lower() == lowered]
    if exact:
        return exact
    return [a for a in accounts if lowered in str(a.get("name", "")).lower()]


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
    accounts_service=None,
    owner_profile_repo=None,
    owner_chat_id: str = "owner",
    recurring_payments_service=None,
    correction_rules_service=None,
    categories_service=None,
    memory=None,
) -> ToolRegistry:
    registry = ToolRegistry()

    async def _resolve_account_refs(
        payload: AddTransactionInput,
    ) -> tuple[str | None, str | None]:
        """Turn account references (ids or names) into real account ids.

        Expenses/income with no account fall through to the default
        account ("pick one"). Transfers must end up with a concrete
        destination — if it's missing or ambiguous, AccountChoiceNeeded
        makes the orchestrator ask the owner ("ask").
        """
        if accounts_service is None:
            return payload.account_id, payload.destination_account_id

        accounts = await accounts_service.list_accounts()
        source_id = payload.account_id
        if source_id:
            matches = _match_account(source_id, accounts)
            if len(matches) == 1:
                source_id = matches[0]["$id"]
            elif accounts:
                raise AccountChoiceNeeded(
                    field="account_id",
                    candidates=accounts,
                    question="Which account did this come from?",
                )
            else:
                # No accounts exist yet — let the default-account logic
                # create the wallet instead of storing a dangling id.
                source_id = None

        if payload.type != "transfer":
            return source_id, payload.destination_account_id

        if source_id is None:
            # Resolve the implicit source to the current default so it
            # isn't offered as its own transfer destination.
            default = await accounts_service._repo.get_default()
            if default:
                source_id = default.get("$id")

        destinations = [a for a in accounts if a.get("$id") != source_id]
        if not destinations:
            raise ValueError(
                "a transfer needs a second account — say 'create account ...' first"
            )
        dest_id = payload.destination_account_id
        if dest_id:
            matches = _match_account(dest_id, destinations)
            if len(matches) == 1:
                return source_id, matches[0]["$id"]
        raise AccountChoiceNeeded(
            field="destination_account_id",
            candidates=destinations,
            question="Which account should receive it?",
        )

    async def add_transaction(payload: AddTransactionInput) -> dict:
        from pedro.app.finance.schemas import TransactionCreate, TransactionSource, TransactionType

        account_id, destination_account_id = await _resolve_account_refs(payload)
        return await transactions_service.add(
            TransactionCreate(
                type=TransactionType(payload.type),
                amount=payload.amount,
                account_id=account_id,
                destination_account_id=destination_account_id,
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

    async def compare_period_summary(payload: ComparePeriodSummaryInput) -> dict:
        return await report_service.compare_periods(
            period=payload.period,
            days=payload.days,
            start_date=payload.start_date.date() if payload.start_date else None,
            end_date=payload.end_date.date() if payload.end_date else None,
        )

    async def get_spending_anomalies(payload: GetSpendingAnomaliesInput) -> dict:
        return await report_service.spending_anomalies(
            days=payload.days,
            lookback_days=payload.lookback_days,
            min_amount=payload.min_amount,
        )

    async def get_cashflow_forecast(payload: GetCashflowForecastInput) -> dict:
        return await report_service.cashflow_forecast(days=payload.days)

    async def get_period_summary(payload: GetPeriodSummaryInput) -> dict:
        return await report_service.period_summary(
            period=payload.period,
            days=payload.days,
            start_date=payload.start_date.date() if payload.start_date else None,
            end_date=payload.end_date.date() if payload.end_date else None,
        )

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
        if payload.checkin_frequency is not None:
            merged["checkinFrequency"] = payload.checkin_frequency
        if payload.max_proactive_per_day is not None:
            merged["maxProactivePerDay"] = payload.max_proactive_per_day
        try:
            return await settings_service.upsert_default(merged)
        except Exception as exc:
            # Older deployments may not have the attribute yet.
            if "Unknown attribute" in str(exc) and "maxProactivePerDay" in merged:
                merged.pop("maxProactivePerDay", None)
                return await settings_service.upsert_default(merged)
            raise

    async def update_owner_profile(payload: UpdateOwnerProfileInput) -> dict:
        if owner_profile_repo is None:
            raise RuntimeError("owner_profile_repo not wired")
        existing = await owner_profile_repo.get_or_create(
            {
                "telegramUserId": owner_chat_id,
                "telegramChatId": owner_chat_id,
            }
        )
        return await owner_profile_repo.update(
            existing["$id"],
            {
                "displayName": payload.display_name,
                "updatedAt": datetime.now(timezone.utc).isoformat(),
            },
        )

    async def create_account(payload: CreateAccountInput) -> dict:
        if accounts_service is None:
            raise RuntimeError("accounts_service not wired")
        return await accounts_service.create(
            name=payload.name,
            account_type=payload.account_type,
            currency=payload.currency,
            opening_balance=payload.opening_balance,
            is_default=payload.is_default,
        )

    async def list_accounts(_: ListAccountsInput) -> dict:
        if accounts_service is None:
            raise RuntimeError("accounts_service not wired")
        return {"items": await accounts_service.list_accounts()}

    async def get_account_balances(payload: GetAccountBalancesInput) -> dict:
        if accounts_service is None:
            raise RuntimeError("accounts_service not wired")
        as_of = payload.as_of_date.isoformat() if payload.as_of_date else None
        return await accounts_service.balances(as_of=as_of)

    async def reconcile_account(payload: ReconcileAccountInput) -> dict:
        if accounts_service is None:
            raise RuntimeError("accounts_service not wired")
        return await accounts_service.reconcile(
            account_id=payload.account_id,
            actual_balance=payload.actual_balance,
        )

    async def find_transactions(payload: FindTransactionsInput) -> dict:
        items = await transactions_service.find(
            amount=payload.amount,
            category=payload.category,
            tx_type=payload.tx_type,
            merchant=payload.merchant,
            start_date=payload.start_date.date() if payload.start_date else None,
            end_date=payload.end_date.date() if payload.end_date else None,
            limit=payload.limit,
        )
        return {"items": items}

    async def update_transaction(payload: UpdateTransactionInput) -> dict:
        from pedro.app.finance.schemas import TransactionType, TransactionUpdate

        return await transactions_service.update(
            payload.document_id,
            TransactionUpdate(
                type=TransactionType(payload.type) if payload.type else None,
                amount=payload.amount,
                account_id=payload.account_id,
                destination_account_id=payload.destination_account_id,
                category=payload.category,
                merchant=payload.merchant,
                date=payload.date,
                notes=payload.notes,
            ),
        )

    async def delete_transaction(payload: DeleteTransactionInput) -> dict:
        existing = await transactions_service.get(payload.document_id)
        await transactions_service.delete(payload.document_id)
        return existing

    async def delete_goal(payload: DeleteGoalInput) -> dict:
        return await goals_service.delete(payload.goal_id)

    async def update_goal_progress(payload: UpdateGoalProgressInput) -> dict:
        return await goals_service.update_progress(
            payload.goal_id, payload.current_amount
        )

    async def remember_fact(payload: RememberFactInput) -> dict:
        if memory is None:
            return {"stored": False, "reason": "memory not wired"}
        doc = await memory.write(kind="fact", content=payload.content, importance=payload.importance)
        return {"stored": True, "id": doc.get("$id", ""), "content": payload.content}

    async def delete_budget(payload: DeleteBudgetInput) -> dict:
        return await budgets_service.delete(payload.budget_id)

    async def update_budget(payload: UpdateBudgetInput) -> dict:
        return await budgets_service.update(
            payload.budget_id,
            name=payload.name,
            amount=payload.amount,
        )

    async def create_category(payload: CreateCategoryInput) -> dict:
        from pedro.app.appwrite.repositories import CategoriesRepository

        repo = categories_service._repo if categories_service else None
        if repo is None:
            return {"created": False, "reason": "categories service not wired"}
        now = datetime.now(timezone.utc).isoformat()
        return await repo.create({
            "slug": payload.slug,
            "label": payload.label,
            "kind": payload.kind,
            "icon": "",
            "isSystem": False,
            "createdAt": now,
        })

    async def list_categories(payload: ListCategoriesInput) -> dict:
        del payload
        repo = categories_service._repo if categories_service else None
        if repo is None:
            return {"categories": []}
        items = await repo.list()
        return {"categories": items}

    async def delete_account(payload: DeleteAccountInput) -> dict:
        return await accounts_service.delete(payload.account_id)

    async def list_correction_rules(payload: ListCorrectionRulesInput) -> dict:
        del payload
        repo = correction_rules_service._repo if correction_rules_service else None
        if repo is None:
            return {"rules": []}
        items = await repo.list()
        return {"rules": items}

    async def delete_correction_rule(payload: DeleteCorrectionRuleInput) -> dict:
        if correction_rules_service is None:
            raise RuntimeError("correction_rules_service not wired")
        existing = await correction_rules_service._repo.get(payload.rule_id)
        await correction_rules_service._repo.delete(payload.rule_id)
        return existing

    async def update_recurring_payment(payload: UpdateRecurringPaymentInput) -> dict:
        from pedro.app.finance.schemas import (
            RecurringPaymentFrequency,
            RecurringPaymentStatus,
            RecurringPaymentUpdate,
        )

        if recurring_payments_service is None:
            raise RuntimeError("recurring_payments_service not wired")
        update = RecurringPaymentUpdate(
            name=payload.name,
            amount=payload.amount,
            category=payload.category,
            merchant=payload.merchant,
            billing_cycle=RecurringPaymentFrequency(payload.billing_cycle) if payload.billing_cycle else None,
            interval_count=payload.interval_count,
            status=RecurringPaymentStatus(payload.status) if payload.status else None,
        )
        return await recurring_payments_service.update(payload.document_id, update)

    async def add_budget(payload: AddBudgetInput) -> dict:
        from datetime import timedelta
        from calendar import monthrange

        from pedro.app.finance.schemas import BudgetCreate, BudgetPeriod

        start = (
            date.fromisoformat(payload.period_start)
            if payload.period_start
            else date.today()
        )
        if payload.period_end:
            end = date.fromisoformat(payload.period_end)
        elif payload.period == "monthly":
            _, last_day = monthrange(start.year, start.month)
            end = date(start.year, start.month, last_day)
        elif payload.period == "weekly":
            end = start + timedelta(days=6)
        else:
            end = start
        return await budgets_service.create(
            BudgetCreate(
                name=payload.name,
                category=payload.category,
                amount=payload.amount,
                currency=payload.currency,
                period=BudgetPeriod(payload.period),
                period_start=start,
                period_end=end,
            )
        )

    async def add_recurring_payment(payload: AddRecurringPaymentInput) -> dict:
        from pedro.app.finance.schemas import (
            RecurringPaymentCreate,
            RecurringPaymentFrequency,
            TransactionType,
        )

        if recurring_payments_service is None:
            raise RuntimeError("recurring_payments_service not wired")
        start = payload.start_date.date() if payload.start_date else date.today()
        category = payload.category
        if category == "other_expense" and payload.type == "income":
            category = "other_income"
        create = RecurringPaymentCreate(
            name=payload.name,
            type=TransactionType(payload.type),
            amount=payload.amount,
            currency=payload.currency,
            account_id=payload.account_id,
            category=category,
            merchant=payload.merchant,
            billing_cycle=RecurringPaymentFrequency(payload.billing_cycle),
            interval_count=payload.interval_count,
            start_date=start,
            next_due_date=payload.next_due_date.date() if payload.next_due_date else None,
            auto_create_transaction=payload.auto_create_transaction,
            notes=payload.notes,
        )
        try:
            return await recurring_payments_service.create(create)
        except Exception as exc:
            err = str(exc)
            if "Unknown attribute" in err and "accountId" in err:
                create.account_id = None
                return await recurring_payments_service.create(create)
            raise

    async def list_recurring_payments(payload: ListRecurringPaymentsInput) -> dict:
        if recurring_payments_service is None:
            raise RuntimeError("recurring_payments_service not wired")
        items = await recurring_payments_service.list(
            status=payload.status, limit=payload.limit
        )
        return {"items": items}

    async def mark_recurring_paid(payload: MarkRecurringPaidInput) -> dict:
        if recurring_payments_service is None:
            raise RuntimeError("recurring_payments_service not wired")
        return await recurring_payments_service.mark_paid(
            payload.document_id,
            paid_date=payload.paid_date.date() if payload.paid_date else None,
            create_transaction=payload.create_transaction,
            notes=payload.notes,
        )

    async def delete_recurring_payment(payload: DeleteRecurringPaymentInput) -> dict:
        if recurring_payments_service is None:
            raise RuntimeError("recurring_payments_service not wired")
        return await recurring_payments_service.delete(payload.document_id)

    registry.register(
        Tool(
            name="add_transaction",
            description=(
                "Log an expense, income, transfer, or adjustment. "
                "account_id/destination_account_id accept an account id or name; "
                "omit account_id to use the default account. Transfers need a "
                "destination — omit it if unstated and the owner will be asked."
            ),
            input_model=AddTransactionInput,
            handler=add_transaction,
        )
    )
    registry.register(
        Tool(
            name="create_budget",
            description="Create a new budget. The LLM should auto-compute period_start/period_end if not given (period_start defaults to today, period_end computed from period).",
            input_model=AddBudgetInput,
            handler=add_budget,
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
            name="compare_period_summary",
            description="Compare a current period against the previous matching period using deterministic finance data.",
            input_model=ComparePeriodSummaryInput,
            handler=compare_period_summary,
        )
    )
    registry.register(
        Tool(
            name="get_spending_anomalies",
            description="Detect unusual spending in the recent window compared with prior history.",
            input_model=GetSpendingAnomaliesInput,
            handler=get_spending_anomalies,
        )
    )
    registry.register(
        Tool(
            name="get_cashflow_forecast",
            description="Project spending and end balance for the next N days using deterministic history.",
            input_model=GetCashflowForecastInput,
            handler=get_cashflow_forecast,
        )
    )
    registry.register(
        Tool(
            name="get_period_summary",
            description="Aggregate spending and income for a day, week, month, or custom date range, including net and closing balance.",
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
            description=(
                "Update tone, roast level, or proactive message preferences: "
                "enable/disable proactive messages, check-in frequency "
                "(low|medium|high), and max proactive messages per day."
            ),
            input_model=UpdateSettingsInput,
            handler=update_settings,
        )
    )
    registry.register(
        Tool(
            name="update_owner_profile",
            description="Update durable owner profile fields like display name. Use when the user tells you their name or how to address them.",
            input_model=UpdateOwnerProfileInput,
            handler=update_owner_profile,
        )
    )
    registry.register(
        Tool(
            name="create_account",
            description="Create a tracked account or wallet with an opening balance for real-world balance tracking.",
            input_model=CreateAccountInput,
            handler=create_account,
        )
    )
    registry.register(
        Tool(
            name="list_accounts",
            description="List the user's active accounts and wallets.",
            input_model=ListAccountsInput,
            handler=list_accounts,
        )
    )
    registry.register(
        Tool(
            name="get_account_balances",
            description="Get current or as-of balances for tracked accounts using opening balances plus transactions.",
            input_model=GetAccountBalancesInput,
            handler=get_account_balances,
        )
    )
    registry.register(
        Tool(
            name="reconcile_account",
            description="Reconcile an account to an actual observed balance and store the adjustment in the account baseline.",
            input_model=ReconcileAccountInput,
            handler=reconcile_account,
        )
    )
    registry.register(
        Tool(
            name="find_transactions",
            description="Find recent transactions by amount, category, type, merchant, or date range. Use this first when the owner refers to a past transaction vaguely.",
            input_model=FindTransactionsInput,
            handler=find_transactions,
        )
    )
    registry.register(
        Tool(
            name="update_transaction",
            description="Correct a transaction by document id when the owner wants to fix amount, category, merchant, note, date, or type.",
            input_model=UpdateTransactionInput,
            handler=update_transaction,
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
    registry.register(
        Tool(
            name="add_recurring_payment",
            description="Create a recurring payment (rent, salary, subscription, etc.). Use when the user describes a money event that repeats on a schedule. start_date defaults to today if omitted.",
            input_model=AddRecurringPaymentInput,
            handler=add_recurring_payment,
        )
    )
    registry.register(
        Tool(
            name="list_recurring_payments",
            description="List recurring payments. Use when the user asks what bills/subscriptions/income are scheduled.",
            input_model=ListRecurringPaymentsInput,
            handler=list_recurring_payments,
        )
    )
    registry.register(
        Tool(
            name="mark_recurring_paid",
            description="Mark a recurring payment as paid. Auto-creates a transaction and advances the next due date.",
            input_model=MarkRecurringPaidInput,
            handler=mark_recurring_paid,
        )
    )
    registry.register(
        Tool(
            name="delete_recurring_payment",
            description="Delete a recurring payment by document id.",
            input_model=DeleteRecurringPaymentInput,
            handler=delete_recurring_payment,
        )
    )
    registry.register(
        Tool(
            name="update_recurring_payment",
            description="Update a recurring payment's name, amount, category, merchant, billing cycle, interval count, or status.",
            input_model=UpdateRecurringPaymentInput,
            handler=update_recurring_payment,
        )
    )
    registry.register(
        Tool(
            name="update_goal_progress",
            description="Update the current saved amount on a goal by goal id.",
            input_model=UpdateGoalProgressInput,
            handler=update_goal_progress,
        )
    )
    registry.register(
        Tool(
            name="remember_fact",
            description="Store a durable fact or preference the owner wants Pedro to remember long-term.",
            input_model=RememberFactInput,
            handler=remember_fact,
        )
    )
    registry.register(
        Tool(
            name="create_category",
            description="Create a new transaction category with a slug and label. Use when the owner asks to add a custom spending or income category.",
            input_model=CreateCategoryInput,
            handler=create_category,
        )
    )
    registry.register(
        Tool(
            name="list_categories",
            description="List all available transaction categories with their slugs and labels.",
            input_model=ListCategoriesInput,
            handler=list_categories,
        )
    )
    registry.register(
        Tool(
            name="delete_budget",
            description="Delete a budget by document id.",
            input_model=DeleteBudgetInput,
            handler=delete_budget,
        )
    )
    registry.register(
        Tool(
            name="update_budget",
            description="Update a budget's name or amount by document id.",
            input_model=UpdateBudgetInput,
            handler=update_budget,
        )
    )
    registry.register(
        Tool(
            name="delete_account",
            description="Close (soft-delete) an account or wallet by account id.",
            input_model=DeleteAccountInput,
            handler=delete_account,
        )
    )
    registry.register(
        Tool(
            name="list_correction_rules",
            description="List all merchant-to-category auto-correction rules the system has learned.",
            input_model=ListCorrectionRulesInput,
            handler=list_correction_rules,
        )
    )
    registry.register(
        Tool(
            name="delete_correction_rule",
            description="Delete a merchant-to-category auto-correction rule by its document id.",
            input_model=DeleteCorrectionRuleInput,
            handler=delete_correction_rule,
        )
    )

    return registry
