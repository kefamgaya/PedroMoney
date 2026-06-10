from datetime import datetime, timezone

from pedro.app.appwrite.repositories import AccountsRepository


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class AccountsService:
    def __init__(self, repo: AccountsRepository, transactions_repo, database_id: str) -> None:
        self._repo = repo
        self._tx = transactions_repo
        self._database_id = database_id

    async def ensure_default(self, *, currency: str = "TZS") -> dict:
        existing = await self._repo.get_default()
        if existing:
            return existing
        active = await self._repo.list_active()
        if active:
            first = active[0]
            if not first.get("isDefault"):
                return await self._repo.update(first["$id"], {"isDefault": True, "updatedAt": _now()})
            return first
        return await self.create(
            name="Main Wallet",
            account_type="cash",
            currency=currency,
            opening_balance=0,
            is_default=True,
        )

    async def create(
        self,
        *,
        name: str,
        account_type: str,
        currency: str = "TZS",
        opening_balance: int = 0,
        is_default: bool = False,
    ) -> dict:
        if is_default:
            current = await self._repo.get_default()
            if current:
                await self._repo.update(current["$id"], {"isDefault": False, "updatedAt": _now()})
        return await self._repo.create(
            {
                "name": name,
                "type": account_type,
                "currency": currency,
                "openingBalance": opening_balance,
                "isDefault": is_default,
                "status": "active",
                "createdAt": _now(),
                "updatedAt": _now(),
            }
        )

    async def list_accounts(self) -> list[dict]:
        return await self._repo.list_active()

    async def delete(self, account_id: str) -> dict:
        existing = await self._repo.get(account_id)
        await self._repo.update(account_id, {"status": "closed", "updatedAt": _now()})
        return existing

    async def reconcile(self, *, account_id: str, actual_balance: int) -> dict:
        account = await self._repo.get(account_id)
        balances = await self.balances()
        current = next((r for r in balances["accounts"] if r["account"].get("$id") == account_id), None)
        computed = int((current or {}).get("balance", 0))
        delta = actual_balance - computed
        updated = await self._repo.update(
            account_id,
            {
                "openingBalance": int(account.get("openingBalance", 0)) + delta,
                "lastReconciledBalance": actual_balance,
                "lastReconciledAt": _now(),
                "updatedAt": _now(),
            },
        )
        return {
            "account": updated,
            "previous_computed_balance": computed,
            "actual_balance": actual_balance,
            "delta": delta,
        }

    async def balances(self, *, as_of: str | None = None) -> dict:
        accounts = await self._repo.list_active()
        txs = (
            await self._tx.list_until(as_of)
            if as_of
            else await self._tx.list_all_transactions()
        )
        rows: list[dict] = []
        for account in accounts:
            balance = int(account.get("openingBalance", 0))
            account_id = account.get("$id")
            account_currency = account.get("currency") or "TZS"
            for tx in txs:
                if (tx.get("currency") or "TZS") != account_currency:
                    continue
                amount = int(tx.get("amount", 0))
                if tx.get("type") == "transfer":
                    if tx.get("accountId") == account_id:
                        balance -= amount
                    if tx.get("destinationAccountId") == account_id:
                        balance += amount
                    continue
                if tx.get("accountId") != account_id:
                    continue
                if tx.get("type") == "income":
                    balance += amount
                elif tx.get("type") == "expense":
                    balance -= amount
                elif tx.get("type") == "adjustment":
                    balance += amount
            rows.append(
                {
                    "account": account,
                    "balance": balance,
                }
            )
        total = sum(int(r["balance"]) for r in rows)
        totals_by_currency: dict[str, int] = {}
        for r in rows:
            currency = r["account"].get("currency") or "TZS"
            totals_by_currency[currency] = totals_by_currency.get(currency, 0) + int(r["balance"])
        return {
            "accounts": rows,
            "total_balance": total,
            "totals_by_currency": totals_by_currency,
        }
