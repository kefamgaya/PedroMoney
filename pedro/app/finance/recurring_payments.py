"""Recurring payments service.

A recurring payment is a scheduled money event: rent, salary, Netflix,
gym, etc. It can be an expense or income. Marking it paid optionally
auto-creates a transaction in the canonical ledger and advances the
next_due_date by the billing cycle.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from pedro.app.appwrite.repositories import (
    RecurringPaymentsRepository,
    TransactionsRepository,
    write_audit_log,
)
from pedro.app.finance.categories import CategoriesService
from pedro.app.finance.schemas import (
    RecurringPaymentCreate,
    RecurringPaymentFrequency,
    RecurringPaymentUpdate,
    TransactionCreate,
    TransactionSource,
    TransactionType,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _to_doc(payload: RecurringPaymentCreate) -> dict[str, Any]:
    next_due = payload.next_due_date or payload.start_date
    doc: dict[str, Any] = {
        "name": payload.name,
        "type": payload.type.value,
        "amount": payload.amount,
        "currency": payload.currency,
        "categoryId": payload.category,
        "merchant": payload.merchant or "",
        "billingCycle": payload.billing_cycle.value,
        "intervalCount": payload.interval_count,
        "startDate": payload.start_date.isoformat(),
        "nextDueDate": next_due.isoformat(),
        "lastPaidDate": None,
        "status": "active",
        "autoCreateTransaction": payload.auto_create_transaction,
        "notes": payload.notes or "",
        "createdAt": _now(),
        "updatedAt": _now(),
    }
    if payload.account_id:
        doc["accountId"] = payload.account_id
    return doc


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    if "T" in value:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    return date.fromisoformat(value)


def _advance_due(
    current: date, cycle: str, interval: int
) -> date:
    if cycle == RecurringPaymentFrequency.DAILY.value:
        return current + timedelta(days=interval)
    if cycle == RecurringPaymentFrequency.WEEKLY.value:
        return current + timedelta(weeks=interval)
    if cycle == RecurringPaymentFrequency.BIWEEKLY.value:
        return current + timedelta(weeks=2 * interval)
    if cycle == RecurringPaymentFrequency.MONTHLY.value:
        month = current.month - 1 + interval
        year = current.year + month // 12
        month = month % 12 + 1
        day = min(current.day, _days_in_month(year, month))
        return date(year, month, day)
    if cycle == RecurringPaymentFrequency.QUARTERLY.value:
        return _advance_due(current, RecurringPaymentFrequency.MONTHLY.value, 3 * interval)
    if cycle == RecurringPaymentFrequency.YEARLY.value:
        try:
            return current.replace(year=current.year + interval)
        except ValueError:
            return current.replace(year=current.year + interval, day=28)
    return current


def _days_in_month(year: int, month: int) -> int:
    if month == 12:
        return 31
    next_first = date(year, month + 1, 1)
    last = next_first - timedelta(days=1)
    return last.day


class RecurringPaymentsService:
    def __init__(
        self,
        repo: RecurringPaymentsRepository,
        transactions_repo: TransactionsRepository,
        categories: CategoriesService,
        database_id: str,
        *,
        transactions_service=None,
    ) -> None:
        self._repo = repo
        self._tx = transactions_repo
        self._categories = categories
        self._database_id = database_id
        self._tx_service = transactions_service

    async def create(self, payload: RecurringPaymentCreate) -> dict[str, Any]:
        await self._categories.resolve(payload.category)
        data = _to_doc(payload)
        doc = await self._repo.create(data)
        await self._audit(doc, "create", data)
        return doc

    async def update(self, document_id: str, payload: RecurringPaymentUpdate) -> dict[str, Any]:
        existing = dict(await self._repo.get(document_id))
        changes: dict[str, Any] = {}
        if payload.name is not None and payload.name != existing.get("name"):
            changes["name"] = payload.name
        if payload.amount is not None and payload.amount != existing.get("amount"):
            changes["amount"] = payload.amount
        if payload.account_id is not None and payload.account_id != existing.get("accountId"):
            changes["accountId"] = payload.account_id
        if payload.category is not None and payload.category != existing.get("categoryId"):
            await self._categories.resolve(payload.category)
            changes["categoryId"] = payload.category
        if payload.merchant is not None and payload.merchant != existing.get("merchant"):
            changes["merchant"] = payload.merchant
        if payload.billing_cycle is not None and payload.billing_cycle.value != existing.get(
            "billingCycle"
        ):
            changes["billingCycle"] = payload.billing_cycle.value
        if payload.interval_count is not None and payload.interval_count != existing.get(
            "intervalCount"
        ):
            changes["intervalCount"] = payload.interval_count
        if payload.next_due_date is not None:
            new_iso = payload.next_due_date.isoformat()
            if new_iso != existing.get("nextDueDate"):
                changes["nextDueDate"] = new_iso
        if payload.status is not None and payload.status.value != existing.get("status"):
            changes["status"] = payload.status.value
        if payload.auto_create_transaction is not None and payload.auto_create_transaction != existing.get(
            "autoCreateTransaction"
        ):
            changes["autoCreateTransaction"] = payload.auto_create_transaction
        if payload.notes is not None and payload.notes != existing.get("notes"):
            changes["notes"] = payload.notes
        if not changes:
            return existing
        changes["updatedAt"] = _now()
        doc = await self._repo.update(document_id, changes)
        await self._audit(doc, "update", changes)
        return doc

    async def delete(self, document_id: str) -> dict[str, Any]:
        existing = await self._repo.get(document_id)
        await self._repo.delete(document_id)
        await self._audit(existing, "delete", {"deleted": True})
        return existing

    async def list(
        self, *, status: str | None = "active", limit: int = 50
    ) -> list[dict[str, Any]]:
        from appwrite.query import Query

        queries: list[Any] = [Query.limit(limit)]
        if status is not None:
            queries.insert(0, Query.equal("status", status))
        return await self._repo.list(queries=queries)

    async def list_due(self, now: date | None = None) -> list[dict[str, Any]]:
        ref = (now or datetime.now(timezone.utc).date()).isoformat()
        return await self._repo.list_due(ref)

    async def find_active_by_name(self, name: str) -> dict[str, Any] | None:
        lowered = name.lower().strip()
        active = await self._repo.list_active()
        for rp in active:
            if lowered and lowered in rp.get("name", "").lower():
                return rp
        return None

    async def mark_paid(
        self,
        document_id: str,
        *,
        paid_date: date | None = None,
        create_transaction: bool = True,
        notes: str | None = None,
    ) -> dict[str, Any]:
        existing = dict(await self._repo.get(document_id))
        status = existing.get("status", "active")
        if status != "active":
            name = existing.get("name", "that payment")
            raise ValueError(f"'{name}' is {status} — set it back to active first")
        paid = paid_date or datetime.now(timezone.utc).date()
        if existing.get("lastPaidDate") == paid.isoformat():
            # Already marked paid for this date (double-tap or retried
            # confirmation) — don't create a second transaction or
            # advance the due date again.
            return {
                "recurring": existing,
                "transaction": None,
                "next_due_date": existing.get("nextDueDate"),
                "already_paid": True,
            }
        cycle = existing.get("billingCycle", "monthly")
        interval = int(existing.get("intervalCount", 1) or 1)
        current_due = _parse_date(existing.get("nextDueDate")) or paid
        next_due = _advance_due(current_due, cycle, interval)
        tx_doc: dict[str, Any] | None = None
        if create_transaction and existing.get("autoCreateTransaction", True):
            tx_service = self._tx_service
            if tx_service is None:
                from pedro.app.finance.transactions import TransactionsService

                tx_service = TransactionsService(
                    self._tx, self._categories, self._database_id
                )
            tx_doc = await tx_service.add(
                TransactionCreate(
                    type=TransactionType(existing.get("type", "expense")),
                    amount=int(existing.get("amount", 0)),
                    currency=existing.get("currency", "TZS"),
                    account_id=existing.get("accountId") or None,
                    category=existing.get("categoryId", "other_expense"),
                    merchant=existing.get("merchant") or None,
                    date=datetime.combine(paid, datetime.min.time()),
                    notes=notes or f"Recurring: {existing.get('name', '')}",
                    source=TransactionSource.TELEGRAM_TEXT,
                    raw_text=f"recurring:{existing.get('name', '')}",
                    is_recurring=True,
                    confidence=1.0,
                )
            )
        changes = {
            "lastPaidDate": paid.isoformat(),
            "nextDueDate": next_due.isoformat(),
            "updatedAt": _now(),
        }
        doc = await self._repo.update(document_id, changes)
        await self._audit(
            doc,
            "mark_paid",
            {**changes, "transactionId": (tx_doc or {}).get("$id", "")},
        )
        return {
            "recurring": doc,
            "transaction": tx_doc,
            "next_due_date": next_due.isoformat(),
        }

    async def _audit(self, doc: dict, action: str, changes: dict) -> None:
        await write_audit_log(
            self._repo._db,
            self._database_id,
            entity_type="recurring_payment",
            entity_id=doc.get("$id", ""),
            action=action,
            changes=changes,
        )
