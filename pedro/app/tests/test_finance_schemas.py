import os
from datetime import date, datetime

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", "super-secret")
os.environ.setdefault("PEDRO_OWNER_CHAT_ID", "123456")
os.environ.setdefault("APPWRITE_PROJECT_ID", "test-project")
os.environ.setdefault("APPWRITE_API_KEY", "test-key")

import pytest
from pydantic import ValidationError

from pedro.app.finance.schemas import (
    BudgetCreate,
    GoalCreate,
    GoalPriority,
    TransactionCreate,
    TransactionSource,
    TransactionType,
    TransactionUpdate,
)


def test_transaction_create_happy() -> None:
    tx = TransactionCreate(
        type=TransactionType.EXPENSE,
        amount=45000,
        category="food",
        date=datetime(2026, 6, 1, 12, 0),
    )
    assert tx.type == TransactionType.EXPENSE
    assert tx.amount == 45000
    assert tx.currency == "TZS"
    assert tx.source == TransactionSource.TELEGRAM_TEXT


def test_transaction_create_amount_must_be_positive() -> None:
    with pytest.raises(ValidationError):
        TransactionCreate(
            type=TransactionType.EXPENSE,
            amount=0,
            category="food",
            date=datetime(2026, 6, 1),
        )
    with pytest.raises(ValidationError):
        TransactionCreate(
            type=TransactionType.EXPENSE,
            amount=-10,
            category="food",
            date=datetime(2026, 6, 1),
        )


def test_transaction_create_confidence_range() -> None:
    with pytest.raises(ValidationError):
        TransactionCreate(
            type=TransactionType.EXPENSE,
            amount=100,
            category="food",
            date=datetime(2026, 6, 1),
            confidence=1.5,
        )
    with pytest.raises(ValidationError):
        TransactionCreate(
            type=TransactionType.EXPENSE,
            amount=100,
            category="food",
            date=datetime(2026, 6, 1),
            confidence=-0.1,
        )


def test_transaction_create_extra_forbidden() -> None:
    with pytest.raises(ValidationError):
        TransactionCreate(
            type=TransactionType.EXPENSE,
            amount=100,
            category="food",
            date=datetime(2026, 6, 1),
            not_a_field=True,
        )


def test_transaction_update_partial() -> None:
    upd = TransactionUpdate(amount=5000, notes="lunch")
    assert upd.amount == 5000
    assert upd.type is None


def test_budget_create_happy() -> None:
    b = BudgetCreate(
        name="June Food",
        category="food",
        amount=250000,
        period_start=date(2026, 6, 1),
        period_end=date(2026, 6, 30),
    )
    assert b.warning_threshold == 0.75
    assert b.hard_limit_threshold == 1.0


def test_budget_create_end_after_start() -> None:
    with pytest.raises(ValidationError):
        BudgetCreate(
            name="Bad",
            category="food",
            amount=100,
            period_start=date(2026, 6, 30),
            period_end=date(2026, 6, 1),
        )


def test_budget_create_threshold_range() -> None:
    with pytest.raises(ValidationError):
        BudgetCreate(
            name="x",
            category="food",
            amount=100,
            period_start=date(2026, 6, 1),
            period_end=date(2026, 6, 30),
            warning_threshold=0.0,
        )
    with pytest.raises(ValidationError):
        BudgetCreate(
            name="x",
            category="food",
            amount=100,
            period_start=date(2026, 6, 1),
            period_end=date(2026, 6, 30),
            hard_limit_threshold=2.5,
        )


def test_goal_create_happy() -> None:
    g = GoalCreate(
        name="MacBook",
        target_amount=3000000,
        current_amount=850000,
        deadline=date(2026, 12, 1),
    )
    assert g.priority == GoalPriority.MEDIUM
    assert g.currency == "TZS"


def test_goal_create_non_negative() -> None:
    with pytest.raises(ValidationError):
        GoalCreate(name="x", target_amount=-1)
    with pytest.raises(ValidationError):
        GoalCreate(name="x", target_amount=100, current_amount=-1)
