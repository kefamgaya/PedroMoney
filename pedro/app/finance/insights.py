from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from pedro.app.appwrite.repositories import TransactionsRepository


def _iso(d: date) -> str:
    return d.isoformat()


def _week_bounds(today: date | None = None) -> tuple[date, date, date, date]:
    today = today or date.today()
    this_start = today - timedelta(days=today.weekday())
    last_start = this_start - timedelta(days=7)
    last_end = this_start - timedelta(days=1)
    return this_start, today, last_start, last_end


async def detect_spending_anomalies(
    repo: TransactionsRepository,
    *,
    threshold: float = 0.5,
    today: date | None = None,
) -> list[dict]:
    this_start, this_end, last_start, last_end = _week_bounds(today)
    this_txs, last_txs = await _load_pair(repo, this_start, this_end, last_start, last_end)
    this_by_cat = _sum_by_category(this_txs)
    last_by_cat = _sum_by_category(last_txs)
    anomalies: list[dict] = []
    for cat, amount in this_by_cat.items():
        last_amount = last_by_cat.get(cat, 0)
        if last_amount <= 0:
            continue
        delta = (amount - last_amount) / last_amount
        if delta >= threshold:
            anomalies.append(
                {
                    "category": cat,
                    "this_week": amount,
                    "last_week": last_amount,
                    "delta_pct": round(delta * 100, 1),
                }
            )
    anomalies.sort(key=lambda a: a["delta_pct"], reverse=True)
    return anomalies


async def _load_pair(
    repo: TransactionsRepository, this_start: date, this_end: date, last_start: date, last_end: date
) -> tuple[list[dict], list[dict]]:
    this = await repo.list_in_range(_iso(this_start), _iso(this_end))
    last = await repo.list_in_range(_iso(last_start), _iso(last_end))
    return this, last


def _sum_by_category(txs: list[dict]) -> dict[str, int]:
    totals: dict[str, int] = defaultdict(int)
    for t in txs:
        if t.get("type") == "expense":
            totals[t.get("categoryId", "unknown")] += int(t.get("amount", 0))
    return dict(totals)
