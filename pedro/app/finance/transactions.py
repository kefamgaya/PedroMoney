from datetime import datetime, timezone

from pedro.app.appwrite.repositories import (
    ExpensesRepository,
    IncomeRepository,
    TransactionsRepository,
    write_audit_log,
)
from pedro.app.finance.categories import CategoriesService
from pedro.app.finance.schemas import TransactionCreate, TransactionUpdate


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _to_doc(payload: TransactionCreate, category_slug: str) -> dict:
    now = _now()
    return {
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


class TransactionsService:
    def __init__(
        self,
        repo: TransactionsRepository,
        categories: CategoriesService,
        database_id: str,
    ) -> None:
        self._repo = repo
        self._categories = categories
        self._database_id = database_id
        self._expenses = ExpensesRepository(repo._db, database_id)
        self._income = IncomeRepository(repo._db, database_id)

    async def add(self, payload: TransactionCreate) -> dict:
        cat = await self._categories.resolve(payload.category)
        data = _to_doc(payload, cat["slug"])
        document_id = payload.idempotency_key
        doc = await self._repo.create(data, document_id=document_id)
        await self._sync_mirror_create(doc)
        await self._audit(doc, "create", data)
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
        await self._sync_mirror_update(existing, doc)
        await self._audit(doc, "update", changes)
        return doc

    async def delete(self, document_id: str) -> None:
        existing = await self._repo.get(document_id)
        await self._repo.delete(document_id)
        await self._sync_mirror_delete(existing)
        await self._audit(existing, "delete", {"deleted": True})

    async def list_recent(self, *, limit: int = 20, tx_type: str | None = None) -> list[dict]:
        return await self._repo.list_recent(limit=limit, tx_type=tx_type)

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
