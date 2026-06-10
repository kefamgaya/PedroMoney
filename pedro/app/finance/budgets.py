from datetime import date, datetime, time, timezone
from typing import Any

from pedro.app.appwrite.repositories import BudgetsRepository, TransactionsRepository, write_audit_log
from pedro.app.finance.categories import CategoriesService
from pedro.app.finance.schemas import BudgetCreate, BudgetStatus


def _to_doc(payload: BudgetCreate) -> dict:
    return {
        "name": payload.name,
        "categoryId": payload.category,
        "amount": payload.amount,
        "currency": payload.currency,
        "period": payload.period.value,
        "periodStart": payload.period_start.isoformat(),
        "periodEnd": payload.period_end.isoformat(),
        "warningThreshold": payload.warning_threshold,
        "hardLimitThreshold": payload.hard_limit_threshold,
        "status": "active",
    }


class BudgetsService:
    def __init__(
        self,
        repo: BudgetsRepository,
        transactions_repo: TransactionsRepository,
        categories: CategoriesService,
        database_id: str,
    ) -> None:
        self._repo = repo
        self._tx = transactions_repo
        self._categories = categories
        self._database_id = database_id

    async def create(self, payload: BudgetCreate) -> dict:
        await self._categories.resolve(payload.category)
        data = _to_doc(payload)
        doc = await self._repo.create(data)
        await self._audit(doc, "create", data)
        return doc

    async def get_status(self, budget_id: str) -> dict[str, Any]:
        budget = await self._repo.get(budget_id)
        return await self._status_for(budget)

    async def _status_for(self, budget: dict[str, Any]) -> dict[str, Any]:
        start = _parse_date(budget["periodStart"])
        end = _parse_date(budget["periodEnd"])
        txs = await self._tx.list_in_range(
            datetime.combine(start, time.min).isoformat(),
            datetime.combine(end, time.max).isoformat(),
        )
        budget_currency = budget.get("currency") or "TZS"
        spent = sum(
            int(t["amount"])
            for t in txs
            if t.get("categoryId") == budget["categoryId"]
            and t.get("type") == "expense"
            and (t.get("currency") or "TZS") == budget_currency
        )
        amount = int(budget["amount"])
        remaining = amount - spent
        percent = (spent / amount) if amount else 0.0
        warning = percent >= float(budget.get("warningThreshold", 0.75))
        hard_limit = percent >= float(budget.get("hardLimitThreshold", 1.0))
        return {
            "budget": budget,
            "spent": spent,
            "remaining": remaining,
            "percent": round(percent, 4),
            "warning": warning,
            "hard_limit": hard_limit,
        }

    async def get_statuses_for_active(self) -> list[dict[str, Any]]:
        active = await self._repo.list_active()
        return [await self._status_for(b) for b in active]

    async def update(self, budget_id: str, *, name: str | None = None, amount: int | None = None, status: str | None = None) -> dict:
        changes: dict[str, Any] = {}
        if name is not None:
            changes["name"] = name
        if amount is not None:
            changes["amount"] = amount
        if status is not None:
            changes["status"] = status
        if not changes:
            return await self._repo.get(budget_id)
        changes["updatedAt"] = datetime.now(timezone.utc).isoformat()
        doc = await self._repo.update(budget_id, changes)
        await self._audit(doc, "update", changes)
        return doc

    async def delete(self, budget_id: str) -> dict:
        existing = await self._repo.get(budget_id)
        await self._repo.delete(budget_id)
        await self._audit(existing, "delete", {"deleted": True})
        return existing

    async def _audit(self, doc: dict, action: str, changes: dict) -> None:
        await write_audit_log(
            self._repo._db,
            self._database_id,
            entity_type="budget",
            entity_id=doc.get("$id", ""),
            action=action,
            changes=changes,
        )


def _parse_date(value: str) -> date:
    if "T" in value:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    return date.fromisoformat(value)
