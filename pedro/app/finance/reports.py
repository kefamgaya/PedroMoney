from collections import defaultdict
from datetime import date, datetime, time, timedelta

from pedro.app.appwrite.repositories import TransactionsRepository
from pedro.app.finance.budgets import BudgetsService
from pedro.app.finance.goals import GoalsService


async def weekly_summary(
    transactions_repo: TransactionsRepository,
    budgets_service: BudgetsService,
    goals_service: GoalsService,
    *,
    today: date | None = None,
    accounts_repo=None,
) -> dict:
    return await period_summary(
        transactions_repo,
        budgets_service,
        goals_service,
        period="week",
        today=today,
        accounts_repo=accounts_repo,
    )


async def _opening_balance_total(accounts_repo) -> int:
    """Sum of active accounts' opening balances; 0 when accounts are not wired."""
    if accounts_repo is None:
        return 0
    try:
        accounts = await accounts_repo.list_active()
    except Exception:
        return 0
    return sum(int(a.get("openingBalance", 0)) for a in accounts)


def _ledger_balance(txs: list[dict]) -> int:
    """Net effect of income, expense, and adjustment rows.

    Transfers move money between tracked accounts, so they net to zero
    for the overall balance and are deliberately excluded here.
    """
    total = 0
    for t in txs:
        amount = int(t.get("amount", 0))
        tx_type = t.get("type")
        if tx_type in {"income", "adjustment"}:
            total += amount
        elif tx_type == "expense":
            total -= amount
    return total


async def period_summary(
    transactions_repo: TransactionsRepository,
    budgets_service: BudgetsService,
    goals_service: GoalsService,
    *,
    period: str | None = None,
    days: int | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    today: date | None = None,
    accounts_repo=None,
) -> dict:
    today = today or date.today()
    start, end, label, period_token = _period_bounds(
        period=period,
        days=days,
        start_date=start_date,
        end_date=end_date,
        today=today,
    )
    txs = await transactions_repo.list_in_range(_range_start_iso(start), _range_end_iso(end))
    closing_txs = await transactions_repo.list_until(_range_end_iso(end))

    total_spent = sum(int(t["amount"]) for t in txs if t.get("type") == "expense")
    total_income = sum(int(t["amount"]) for t in txs if t.get("type") == "income")
    closing_balance = await _opening_balance_total(accounts_repo) + _ledger_balance(closing_txs)
    by_category: dict[str, int] = defaultdict(int)
    by_day: dict[str, dict[str, int]] = defaultdict(
        lambda: {"transaction_count": 0, "total_spent": 0, "total_income": 0, "net": 0}
    )
    for t in txs:
        day_key = str(t.get("date", ""))[:10]
        bucket = by_day[day_key]
        bucket["transaction_count"] += 1
        if t.get("type") == "expense":
            amount = int(t.get("amount", 0))
            by_category[t.get("categoryId", "other_expense")] += amount
            bucket["total_spent"] += amount
            bucket["net"] -= amount
        elif t.get("type") == "income":
            amount = int(t.get("amount", 0))
            bucket["total_income"] += amount
            bucket["net"] += amount
    top_categories = sorted(by_category.items(), key=lambda x: -x[1])[:5]

    budget_statuses = await budgets_service.get_statuses_for_active()
    goal_statuses = await goals_service.get_statuses_for_active()

    return {
        "period": period_token,
        "period_label": label,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "week_start": start.isoformat(),
        "today": today.isoformat(),
        "range_days": (end - start).days + 1,
        "transaction_count": len(txs),
        "total_spent": total_spent,
        "total_income": total_income,
        "net": total_income - total_spent,
        "closing_balance": closing_balance,
        "top_categories": [
            {"category": cat, "amount": amount} for cat, amount in top_categories
        ],
        "daily_breakdown": _daily_breakdown(start, end, by_day),
        "budgets": budget_statuses,
        "goals": goal_statuses,
    }


async def compare_periods(
    transactions_repo: TransactionsRepository,
    budgets_service: BudgetsService,
    goals_service: GoalsService,
    *,
    period: str | None = None,
    days: int | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    today: date | None = None,
    accounts_repo=None,
) -> dict:
    today = today or date.today()
    current = await period_summary(
        transactions_repo,
        budgets_service,
        goals_service,
        period=period,
        days=days,
        start_date=start_date,
        end_date=end_date,
        today=today,
        accounts_repo=accounts_repo,
    )
    current_start = date.fromisoformat(current["start"])
    current_end = date.fromisoformat(current["end"])
    span = (current_end - current_start).days + 1
    previous_end = current_start - timedelta(days=1)
    previous_start = previous_end - timedelta(days=span - 1)
    previous = await period_summary(
        transactions_repo,
        budgets_service,
        goals_service,
        start_date=previous_start,
        end_date=previous_end,
        today=today,
        accounts_repo=accounts_repo,
    )
    return {
        "current": current,
        "previous": previous,
        "delta_net": int(current.get("net", 0)) - int(previous.get("net", 0)),
        "delta_spent": int(current.get("total_spent", 0)) - int(previous.get("total_spent", 0)),
        "delta_income": int(current.get("total_income", 0)) - int(previous.get("total_income", 0)),
    }


async def spending_anomalies(
    transactions_repo: TransactionsRepository,
    budgets_service: BudgetsService,
    goals_service: GoalsService,
    *,
    days: int = 7,
    lookback_days: int = 30,
    min_amount: int = 10000,
    today: date | None = None,
) -> dict:
    del budgets_service, goals_service
    today = today or date.today()
    window_start = today - timedelta(days=days - 1)
    baseline_start = window_start - timedelta(days=lookback_days)
    current = await transactions_repo.list_in_range(
        _range_start_iso(window_start),
        _range_end_iso(today),
    )
    baseline = await transactions_repo.list_in_range(
        _range_start_iso(baseline_start),
        _range_end_iso(window_start - timedelta(days=1)),
    )
    baseline_by_category: dict[str, list[int]] = defaultdict(list)
    baseline_by_signature: dict[tuple[str, str, str], list[int]] = defaultdict(list)
    for tx in baseline:
        if tx.get("type") != "expense":
            continue
        category = tx.get("categoryId", "other_expense")
        merchant = str(tx.get("merchant", "") or "")
        baseline_by_category[category].append(int(tx.get("amount", 0)))
        baseline_by_signature[(category, merchant, tx.get("currency", "TZS"))].append(int(tx.get("amount", 0)))

    items: list[dict] = []
    seen_duplicates: set[tuple[str, int, str]] = set()
    for tx in current:
        if tx.get("type") != "expense":
            continue
        amount = int(tx.get("amount", 0))
        if amount < min_amount:
            continue
        category = tx.get("categoryId", "other_expense")
        history = baseline_by_category.get(category, [])
        if len(history) < 2:
            continue
        baseline_amount = sum(history) // len(history)
        if baseline_amount <= 0:
            continue
        if amount >= baseline_amount * 2:
            items.append(
                {
                    "type": "category_spike",
                    "$id": tx.get("$id"),
                    "date": str(tx.get("date", ""))[:10],
                    "amount": amount,
                    "category": category,
                    "baseline_amount": baseline_amount,
                }
            )
        merchant = str(tx.get("merchant", "") or "")
        signature = (category, merchant, tx.get("currency", "TZS"))
        merchant_history = baseline_by_signature.get(signature, [])
        if merchant and len(merchant_history) >= 2:
            merchant_avg = sum(merchant_history) // len(merchant_history)
            if merchant_avg > 0 and amount >= int(merchant_avg * 1.5):
                items.append(
                    {
                        "type": "merchant_jump",
                        "$id": tx.get("$id"),
                        "date": str(tx.get("date", ""))[:10],
                        "amount": amount,
                        "category": category,
                        "merchant": merchant,
                        "baseline_amount": merchant_avg,
                    }
                )
        dup_key = (str(tx.get("date", ""))[:10], amount, merchant)
        if merchant and dup_key not in seen_duplicates:
            duplicates = [
                other
                for other in current
                if other.get("type") == "expense"
                and str(other.get("date", ""))[:10] == dup_key[0]
                and int(other.get("amount", 0)) == amount
                and str(other.get("merchant", "") or "") == merchant
            ]
            if len(duplicates) > 1:
                items.append(
                    {
                        "type": "duplicate_charge",
                        "$id": tx.get("$id"),
                        "date": dup_key[0],
                        "amount": amount,
                        "category": category,
                        "merchant": merchant,
                        "count": len(duplicates),
                        "baseline_amount": amount,
                    }
                )
                seen_duplicates.add(dup_key)
    return {"items": items}


TRAILING_WINDOW_DAYS = 14


async def cashflow_forecast(
    transactions_repo: TransactionsRepository,
    budgets_service: BudgetsService,
    goals_service: GoalsService,
    *,
    days: int = 30,
    today: date | None = None,
    accounts_repo=None,
    recurring_repo=None,
) -> dict:
    del budgets_service, goals_service
    today = today or date.today()
    start = today - timedelta(days=TRAILING_WINDOW_DAYS - 1)
    recent = await transactions_repo.list_in_range(_range_start_iso(start), _range_end_iso(today))
    future_end = today + timedelta(days=days)
    all_txs = await transactions_repo.list_until(_range_end_iso(today))
    current_balance = await _opening_balance_total(accounts_repo) + _ledger_balance(all_txs)
    expense_total = sum(int(t.get("amount", 0)) for t in recent if t.get("type") == "expense")
    daily_expense = expense_total // TRAILING_WINDOW_DAYS
    projected_expenses = daily_expense * days
    projected_income = await _projected_recurring_income(recurring_repo, today, future_end)
    return {
        "start_balance": current_balance,
        "forecast_days": days,
        "average_daily_expense": daily_expense,
        "projected_income": projected_income,
        "projected_expenses": projected_expenses,
        "projected_end_balance": current_balance + projected_income - projected_expenses,
        "window_end": future_end.isoformat(),
    }


async def _projected_recurring_income(recurring_repo, today: date, future_end: date) -> int:
    """Sum scheduled income (salary etc.) due within the forecast window."""
    if recurring_repo is None:
        return 0
    from pedro.app.finance.recurring_payments import _advance_due, _parse_date

    try:
        active = await recurring_repo.list_active()
    except Exception:
        return 0
    total = 0
    for rp in active:
        if rp.get("type") != "income":
            continue
        amount = int(rp.get("amount", 0))
        cycle = rp.get("billingCycle", "monthly")
        interval = int(rp.get("intervalCount", 1) or 1)
        due = _parse_date(rp.get("nextDueDate"))
        occurrences = 0
        while due is not None and due <= future_end and occurrences < 366:
            if due > today:
                total += amount
            occurrences += 1
            advanced = _advance_due(due, cycle, interval)
            if advanced <= due:
                break
            due = advanced
    return total


def _period_bounds(
    *,
    period: str | None,
    days: int | None,
    start_date: date | None,
    end_date: date | None,
    today: date,
) -> tuple[date, date, str, str]:
    if days is not None:
        start = today - timedelta(days=days - 1)
        return start, today, f"Last {days} days", "custom"
    if start_date is not None and end_date is not None:
        return (
            start_date,
            end_date,
            f"{start_date.isoformat()} to {end_date.isoformat()}",
            "custom",
        )
    token = (period or "week").lower()
    if token == "day":
        return today, today, f"Day of {today.isoformat()}", token
    if token == "month":
        start = today.replace(day=1)
        return start, today, today.strftime("Month of %B %Y"), token
    start = today - timedelta(days=today.weekday())
    return start, today, f"Week of {start.isoformat()}", token


def _range_start_iso(value: date) -> str:
    return datetime.combine(value, time.min).isoformat()


def _range_end_iso(value: date) -> str:
    return datetime.combine(value, time.max).isoformat()


def _daily_breakdown(start: date, end: date, by_day: dict[str, dict[str, int]]) -> list[dict]:
    rows: list[dict] = []
    current = start
    while current <= end:
        key = current.isoformat()
        bucket = by_day.get(
            key,
            {"transaction_count": 0, "total_spent": 0, "total_income": 0, "net": 0},
        )
        rows.append({"date": key, **bucket})
        current += timedelta(days=1)
    return rows
