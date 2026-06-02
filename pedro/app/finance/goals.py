from datetime import date, datetime, timezone
from typing import Any

from pedro.app.appwrite.repositories import GoalsRepository, write_audit_log
from pedro.app.finance.schemas import GoalCreate, GoalStatus


def _to_doc(payload: GoalCreate) -> dict:
    return {
        "name": payload.name,
        "targetAmount": payload.target_amount,
        "currentAmount": payload.current_amount,
        "currency": payload.currency,
        "deadline": payload.deadline.isoformat() if payload.deadline else None,
        "priority": payload.priority.value,
        "status": GoalStatus.ACTIVE.value,
        "autoContributeAmount": payload.auto_contribute_amount,
        "createdAt": datetime.now(timezone.utc).isoformat(),
    }


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    if "T" in value:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    return date.fromisoformat(value)


class GoalsService:
    def __init__(self, repo: GoalsRepository, database_id: str) -> None:
        self._repo = repo
        self._database_id = database_id

    async def create(self, payload: GoalCreate) -> dict:
        data = _to_doc(payload)
        doc = await self._repo.create(data)
        await self._audit(doc, "create", data)
        return doc

    async def update_progress(self, goal_id: str, current_amount: int) -> dict:
        existing = await self._repo.get(goal_id)
        if current_amount == existing.get("currentAmount"):
            return existing
        changes = {"currentAmount": current_amount}
        doc = await self._repo.update(goal_id, changes)
        await self._audit(doc, "update", changes)
        return doc

    async def get_status(self, goal_id: str) -> dict[str, Any]:
        goal = await self._repo.get(goal_id)
        target = int(goal["targetAmount"])
        current = int(goal.get("currentAmount", 0))
        remaining = max(target - current, 0)
        percent = (current / target) if target else 0.0
        deadline = _parse_date(goal.get("deadline"))
        days_left: int | None = None
        required_daily: int | None = None
        if deadline is not None:
            days_left = max((deadline - date.today()).days, 0)
            if days_left > 0 and remaining > 0:
                required_daily = -(-remaining // days_left)
        return {
            "goal": goal,
            "current": current,
            "target": target,
            "remaining": remaining,
            "percent": round(percent, 4),
            "deadline": deadline.isoformat() if deadline else None,
            "days_left": days_left,
            "required_daily": required_daily,
            "completed": remaining == 0,
        }

    async def get_statuses_for_active(self) -> list[dict[str, Any]]:
        active = await self._repo.list_active()
        return [await self.get_status(g["$id"]) for g in active]

    async def delete(self, goal_id: str) -> dict:
        existing = await self._repo.get(goal_id)
        await self._repo.delete(goal_id)
        await self._audit(existing, "delete", {"deleted": True})
        return existing

    async def find_active_by_name(self, name: str) -> dict[str, Any] | None:
        lowered = name.lower().strip()
        active = await self._repo.list_active()
        for goal in active:
            if lowered and lowered in goal.get("name", "").lower():
                return goal
        return None

    async def _audit(self, doc: dict, action: str, changes: dict) -> None:
        await write_audit_log(
            self._repo._db,
            self._database_id,
            entity_type="goal",
            entity_id=doc.get("$id", ""),
            action=action,
            changes=changes,
        )
