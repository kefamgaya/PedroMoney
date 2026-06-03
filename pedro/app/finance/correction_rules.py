from datetime import datetime, timezone

from pedro.app.appwrite.repositories import CorrectionRulesRepository


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class CorrectionRulesService:
    def __init__(self, repo: CorrectionRulesRepository) -> None:
        self._repo = repo

    async def match(self, merchant: str | None, *, tx_type: str | None = None) -> dict | None:
        if not merchant:
            return None
        return await self._repo.find_by_merchant(merchant.strip(), tx_type=tx_type)

    async def learn(
        self,
        *,
        merchant: str | None,
        category_id: str | None,
        tx_type: str | None,
    ) -> dict | None:
        if not merchant or not category_id:
            return None
        normalized = merchant.strip()
        existing = await self._repo.find_by_merchant(normalized, tx_type=tx_type)
        if existing and existing.get("categoryId") == category_id:
            return await self._repo.update(
                existing["$id"],
                {
                    "hitCount": int(existing.get("hitCount", 1)) + 1,
                    "updatedAt": _now(),
                },
            )
        if existing:
            return await self._repo.update(
                existing["$id"],
                {
                    "categoryId": category_id,
                    "hitCount": int(existing.get("hitCount", 1)) + 1,
                    "updatedAt": _now(),
                },
            )
        return await self._repo.create(
            {
                "merchant": normalized,
                "txType": tx_type or "",
                "categoryId": category_id,
                "hitCount": 1,
                "createdAt": _now(),
                "updatedAt": _now(),
            }
        )
