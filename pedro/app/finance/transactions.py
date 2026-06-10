from datetime import date, datetime, time, timezone
from typing import Any

from pedro.app.appwrite.repositories import (
    ExpensesRepository,
    IncomeRepository,
    TransactionsRepository,
    write_audit_log,
)
from pedro.app.finance.categories import CategoriesService
from pedro.app.finance.schemas import TransactionCreate, TransactionUpdate
from pedro.app.logging_config import get_logger

log = get_logger("pedro.finance.transactions")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _to_doc(payload: TransactionCreate, category_slug: str) -> dict:
    now = _now()
    doc: dict[str, Any] = {
        "type": payload.type.value,
        "amount": payload.amount,
        "currency": payload.currency,
        "categoryId": category_slug,
        "merchant": payload.merchant or "",
        "date": payload.date.isoformat(),
        "source": payload.source.value,
        "rawText": payload.raw_text or "",
        "confidence": payload.confidence,
        "notes": payload.notes or "",
        "isRecurring": payload.is_recurring,
        "createdAt": now,
        "updatedAt": now,
    }
    if payload.account_id:
        doc["accountId"] = payload.account_id
    if payload.destination_account_id:
        doc["destinationAccountId"] = payload.destination_account_id
    return doc


class TransactionsService:
    def __init__(
        self,
        repo: TransactionsRepository,
        categories: CategoriesService,
        database_id: str,
        *,
        accounts_service=None,
        correction_rules_service=None,
    ) -> None:
        self._repo = repo
        self._categories = categories
        self._database_id = database_id
        self._accounts = accounts_service
        self._correction_rules = correction_rules_service
        self._expenses = ExpensesRepository(repo._db, database_id)
        self._income = IncomeRepository(repo._db, database_id)

    async def add(self, payload: TransactionCreate) -> dict:
        payload = await self._apply_account_defaults(payload)
        payload = await self._apply_correction_rules(payload)
        cat = await self._categories.resolve(payload.category)
        data = _to_doc(payload, cat["slug"])
        document_id = payload.idempotency_key
        doc = await self._repo.create(data, document_id=document_id)
        # The canonical write succeeded; mirror/audit failures must not
        # surface as a tool error or the owner retries and double-logs.
        try:
            await self._sync_mirror_create(doc)
        except Exception as exc:
            log.error("mirror_create_failed", tx_id=doc.get("$id"), error=str(exc))
        try:
            await self._audit(doc, "create", data)
        except Exception as exc:
            log.error("audit_write_failed", tx_id=doc.get("$id"), error=str(exc))
        return doc

    async def get(self, document_id: str) -> dict:
        return await self._repo.get(document_id)

    async def update(self, document_id: str, payload: TransactionUpdate) -> dict:
        existing = dict(await self._repo.get(document_id))
        changes: dict = {}
        if payload.category is not None and payload.category != existing.get("categoryId"):
            cat = await self._categories.resolve(payload.category)
            changes["categoryId"] = cat["slug"]
        if payload.type is not None and payload.type.value != existing.get("type"):
            changes["type"] = payload.type.value
        if payload.amount is not None and payload.amount != existing.get("amount"):
            changes["amount"] = payload.amount
        if payload.account_id is not None and payload.account_id != existing.get("accountId"):
            changes["accountId"] = payload.account_id
        if (
            payload.destination_account_id is not None
            and payload.destination_account_id != existing.get("destinationAccountId")
        ):
            changes["destinationAccountId"] = payload.destination_account_id
        if payload.merchant is not None and payload.merchant != existing.get("merchant"):
            changes["merchant"] = payload.merchant
        if payload.date is not None:
            changes["date"] = payload.date.isoformat()
        if payload.notes is not None and payload.notes != existing.get("notes"):
            changes["notes"] = payload.notes
        if not changes:
            return existing
        changes["updatedAt"] = _now()
        doc = await self._repo.update(document_id, changes)
        try:
            await self._sync_mirror_update(existing, doc)
        except Exception as exc:
            log.error("mirror_update_failed", tx_id=doc.get("$id"), error=str(exc))
        try:
            await self._audit(doc, "update", changes)
        except Exception as exc:
            log.error("audit_write_failed", tx_id=doc.get("$id"), error=str(exc))
        if doc.get("merchant") and doc.get("categoryId") != existing.get("categoryId"):
            await self._learn_correction(doc)
        return doc

    async def delete(self, document_id: str) -> None:
        existing = await self._repo.get(document_id)
        await self._repo.delete(document_id)
        await self._sync_mirror_delete(existing)
        try:
            await self._audit(existing, "delete", {"deleted": True})
        except Exception as exc:
            log.error("audit_write_failed", tx_id=existing.get("$id"), error=str(exc))

    async def list_recent(self, *, limit: int = 20, tx_type: str | None = None) -> list[dict]:
        return await self._repo.list_recent(limit=limit, tx_type=tx_type)

    async def _apply_account_defaults(self, payload: TransactionCreate) -> TransactionCreate:
        if self._accounts is None:
            return payload
        account_id = payload.account_id
        if not account_id and payload.type.value in {"expense", "income", "adjustment"}:
            account = await self._accounts.ensure_default(currency=payload.currency)
            account_id = account.get("$id")
        if not account_id and payload.type.value == "transfer":
            account = await self._accounts.ensure_default(currency=payload.currency)
            account_id = account.get("$id")
        if account_id == payload.account_id:
            return payload
        return payload.model_copy(update={"account_id": account_id})

    async def _apply_correction_rules(self, payload: TransactionCreate) -> TransactionCreate:
        if self._correction_rules is None or not payload.merchant:
            return payload
        rule = await self._correction_rules.match(payload.merchant, tx_type=payload.type.value)
        if not rule or not rule.get("categoryId"):
            return payload
        if payload.category == rule.get("categoryId"):
            return payload
        return payload.model_copy(update={"category": rule["categoryId"]})

    async def _learn_correction(self, doc: dict) -> None:
        if self._correction_rules is None:
            return
        await self._correction_rules.learn(
            merchant=doc.get("merchant") or None,
            category_id=doc.get("categoryId") or None,
            tx_type=doc.get("type") or None,
        )

    async def find(
        self,
        *,
        amount: int | None = None,
        category: str | None = None,
        tx_type: str | None = None,
        merchant: str | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 10,
    ) -> list[dict]:
        query_limit = max(limit * 5, 50)
        if start_date is not None or end_date is not None:
            start = start_date or end_date or date.today()
            end = end_date or start_date or date.today()
            txs = await self._repo.list_in_range(
                datetime.combine(start, time.min).isoformat(),
                datetime.combine(end, time.max).isoformat(),
            )
        else:
            txs = await self._repo.list_recent(limit=query_limit, tx_type=tx_type)

        out: list[dict] = []
        merchant_q = (merchant or "").strip().lower()
        for tx in txs:
            if amount is not None and int(tx.get("amount", 0)) != amount:
                continue
            if category is not None and tx.get("categoryId") != category:
                continue
            if tx_type is not None and tx.get("type") != tx_type:
                continue
            if merchant_q and merchant_q not in str(tx.get("merchant", "")).lower():
                continue
            out.append(tx)
            if len(out) >= limit:
                break
        return out

    async def _audit(self, doc: dict, action: str, changes: dict) -> None:
        await write_audit_log(
            self._repo._db,
            self._database_id,
            entity_type="transaction",
            entity_id=doc.get("$id", ""),
            action=action,
            changes=changes,
        )

    async def _sync_mirror_create(self, doc: dict) -> None:
        repo = self._mirror_repo(doc.get("type"))
        if repo is None:
            return
        await repo.create(self._mirror_payload(doc), document_id=doc.get("$id"))

    async def _sync_mirror_update(self, before: dict, after: dict) -> None:
        before_repo = self._mirror_repo(before.get("type"))
        after_repo = self._mirror_repo(after.get("type"))
        doc_id = after.get("$id")
        if before_repo is not None and before_repo is not after_repo:
            try:
                await before_repo.delete(doc_id)
            except Exception:
                pass
        if after_repo is None:
            return
        payload = self._mirror_payload(after)
        try:
            await after_repo.update(doc_id, payload)
        except Exception:
            await after_repo.create(payload, document_id=doc_id)

    async def _sync_mirror_delete(self, doc: dict) -> None:
        repo = self._mirror_repo(doc.get("type"))
        if repo is None:
            return
        try:
            await repo.delete(doc.get("$id"))
        except Exception:
            pass

    def _mirror_repo(self, tx_type: str | None):
        if tx_type == "expense":
            return self._expenses
        if tx_type == "income":
            return self._income
        return None

    @staticmethod
    def _mirror_payload(doc: dict) -> dict:
        return {
            k: v
            for k, v in doc.items()
            if not k.startswith("$") and k != "data"
        }
