from collections import defaultdict
from datetime import date, timedelta

from pedro.app.appwrite.repositories import TransactionsRepository
from pedro.app.finance.budgets import BudgetsService
from pedro.app.finance.goals import GoalsService


async def weekly_summary(
    transactions_repo: TransactionsRepository,
    budgets_service: BudgetsService,
    goals_service: GoalsService,
    *,
    today: date | None = None,
) -> dict:
    return await period_summary(
        transactions_repo,
        budgets_service,
        goals_service,
        period="week",
        today=today,
    )


async def period_summary(
    transactions_repo: TransactionsRepository,
    budgets_service: BudgetsService,
    goals_service: GoalsService,
    *,
    period: str,
    today: date | None = None,
) -> dict:
    today = today or date.today()
    start, end, label = _period_bounds(period, today)
    txs = await transactions_repo.list_in_range(start.isoformat(), end.isoformat())

    total_spent = sum(int(t["amount"]) for t in txs if t.get("type") == "expense")
    total_income = sum(int(t["amount"]) for t in txs if t.get("type") == "income")
    by_category: dict[str, int] = defaultdict(int)
    for t in txs:
        if t.get("type") == "expense":
            by_category[t.get("categoryId", "other_expense")] += int(t.get("amount", 0))
    top_categories = sorted(by_category.items(), key=lambda x: -x[1])[:5]

    budget_statuses = await budgets_service.get_statuses_for_active()
    goal_statuses = await goals_service.get_statuses_for_active()

    return {
        "period": period,
        "period_label": label,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "week_start": start.isoformat(),
        "today": today.isoformat(),
        "transaction_count": len(txs),
        "total_spent": total_spent,
        "total_income": total_income,
        "net": total_income - total_spent,
        "top_categories": [
            {"category": cat, "amount": amount} for cat, amount in top_categories
        ],
        "budgets": budget_statuses,
        "goals": goal_statuses,
    }


def _period_bounds(period: str, today: date) -> tuple[date, date, str]:
    token = period.lower()
    if token == "day":
        return today, today, f"Day of {today.isoformat()}"
    if token == "month":
        start = today.replace(day=1)
        return start, today, today.strftime("Month of %B %Y")
    start = today - timedelta(days=today.weekday())
    return start, today, f"Week of {start.isoformat()}"
