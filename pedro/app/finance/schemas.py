from datetime import date, datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class TransactionType(str, Enum):
    EXPENSE = "expense"
    INCOME = "income"
    TRANSFER = "transfer"
    ADJUSTMENT = "adjustment"


class TransactionSource(str, Enum):
    TELEGRAM_TEXT = "telegram_text"
    RECEIPT = "receipt"
    MANUAL = "manual"


class BudgetPeriod(str, Enum):
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    CUSTOM = "custom"


class GoalPriority(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class GoalStatus(str, Enum):
    ACTIVE = "active"
    COMPLETED = "completed"
    PAUSED = "paused"


class BudgetStatus(str, Enum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class TransactionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: TransactionType
    amount: int
    currency: str = Field(default="TZS", min_length=1, max_length=8)
    account_id: str | None = Field(default=None, min_length=1, max_length=64)
    destination_account_id: str | None = Field(default=None, min_length=1, max_length=64)
    category: str = Field(min_length=1, max_length=64)
    merchant: str | None = Field(default=None, max_length=128)
    date: datetime
    notes: str | None = Field(default=None, max_length=1024)
    source: TransactionSource = TransactionSource.TELEGRAM_TEXT
    raw_text: str | None = Field(default=None, max_length=2048)
    confidence: float = 1.0
    is_recurring: bool = False
    idempotency_key: str | None = Field(default=None, max_length=64)

    @field_validator("amount")
    @classmethod
    def _amount_positive(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("amount must be positive")
        return v

    @field_validator("confidence")
    @classmethod
    def _confidence_range(cls, v: float) -> float:
        if not 0.0 <= v <= 1.0:
            raise ValueError("confidence must be in [0, 1]")
        return v


class TransactionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: TransactionType | None = None
    amount: int | None = None
    account_id: str | None = None
    destination_account_id: str | None = None
    category: str | None = None
    merchant: str | None = None
    date: datetime | None = None
    notes: str | None = None

    @field_validator("amount")
    @classmethod
    def _amount_positive(cls, v: int | None) -> int | None:
        if v is not None and v <= 0:
            raise ValueError("amount must be positive")
        return v


class BudgetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    category: str = Field(min_length=1, max_length=64)
    amount: int
    currency: str = Field(default="TZS", min_length=1, max_length=8)
    period: BudgetPeriod = BudgetPeriod.MONTHLY
    period_start: date
    period_end: date
    warning_threshold: float = 0.75
    hard_limit_threshold: float = 1.0

    @field_validator("amount")
    @classmethod
    def _amount_positive(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("amount must be positive")
        return v

    @field_validator("warning_threshold", "hard_limit_threshold")
    @classmethod
    def _threshold_range(cls, v: float) -> float:
        if not 0 < v <= 2.0:
            raise ValueError("threshold must be in (0, 2.0]")
        return v

    @field_validator("period_end")
    @classmethod
    def _end_after_start(cls, v: date, info) -> date:
        start = info.data.get("period_start")
        if start is not None and v < start:
            raise ValueError("period_end must be on or after period_start")
        return v


class GoalCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    target_amount: int
    current_amount: int = 0
    currency: str = Field(default="TZS", min_length=1, max_length=8)
    deadline: date | None = None
    priority: GoalPriority = GoalPriority.MEDIUM
    auto_contribute_amount: int = 0

    @field_validator("target_amount", "current_amount", "auto_contribute_amount")
    @classmethod
    def _non_negative(cls, v: int) -> int:
        if v < 0:
            raise ValueError("amounts must be non-negative")
        return v


class RecurringPaymentFrequency(str, Enum):
    DAILY = "daily"
    WEEKLY = "weekly"
    BIWEEKLY = "biweekly"
    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    YEARLY = "yearly"


class RecurringPaymentStatus(str, Enum):
    ACTIVE = "active"
    PAUSED = "paused"
    CANCELLED = "cancelled"


class RecurringPaymentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    type: TransactionType
    amount: int
    currency: str = Field(default="TZS", min_length=1, max_length=8)
    account_id: str | None = Field(default=None, min_length=1, max_length=64)
    category: str = Field(min_length=1, max_length=64)
    merchant: str | None = Field(default=None, max_length=128)
    billing_cycle: RecurringPaymentFrequency = RecurringPaymentFrequency.MONTHLY
    interval_count: int = Field(default=1, ge=1, le=365)
    start_date: date
    next_due_date: date | None = None
    auto_create_transaction: bool = True
    notes: str | None = Field(default=None, max_length=1024)

    @field_validator("amount")
    @classmethod
    def _amount_positive(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("amount must be positive")
        return v

    @field_validator("next_due_date")
    @classmethod
    def _next_after_start(cls, v: date | None, info) -> date | None:
        start = info.data.get("start_date")
        if v is not None and start is not None and v < start:
            raise ValueError("next_due_date must be on or after start_date")
        return v


class RecurringPaymentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=128)
    amount: int | None = Field(default=None, gt=0)
    account_id: str | None = Field(default=None, min_length=1, max_length=64)
    category: str | None = Field(default=None, min_length=1, max_length=64)
    merchant: str | None = Field(default=None, max_length=128)
    billing_cycle: RecurringPaymentFrequency | None = None
    interval_count: int | None = Field(default=None, ge=1, le=365)
    next_due_date: date | None = None
    status: RecurringPaymentStatus | None = None
    auto_create_transaction: bool | None = None
    notes: str | None = Field(default=None, max_length=1024)


class RecurringPaymentMarkPaid(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(min_length=1, max_length=128)
    paid_date: date | None = None
    create_transaction: bool = True
    notes: str | None = Field(default=None, max_length=1024)
