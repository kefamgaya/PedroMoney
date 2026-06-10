"""Proactive message generators.

Two flavors:

1. **Template generators** for event-driven kinds (threshold warnings, goal
   celebrations, weekly reviews) — these have crisp structured data and
   don't need an LLM in the loop.
2. **LLM-driven `llm_checkin`** for random pings. The bot calls the LLM
   with a rich context (memories, recent transactions, budget state,
   owner profile, time of day) and the model picks what to say. The
   safety net (`sanitize` + `enforce_never_target`) is applied before
   anything reaches Telegram.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Protocol

from pedro.app.agent.personality import style
from pedro.app.agent.safety import enforce_never_target, sanitize

CHECKIN_SYSTEM_PROMPT = (
    "You are Pedro, the owner's bro-style personal assistant. Money is your\n"
    "specialty, but you care about the owner as a person, not just their\n"
    "wallet.\n"
    "You are sending a SHORT proactive check-in (1-3 sentences, no lists, no\n"
    "markdown). Open with the owner's display name if known. Speak in the\n"
    "configured tone. Use the context provided to pick something specific\n"
    "and personal, not generic pleasantries. End with one question or one\n"
    "next step, never both. Never invent numbers — only use figures present\n"
    "in the context. If context is empty, send a one-liner hello.\n"
    "Never target identity, income, family, religion, or body. Never roast\n"
    "the owner. Keep it under 280 characters."
)

CHECKIN_FOCUS_INSTRUCTIONS = {
    "personal": (
        "This check-in is about the owner's LIFE, not money. Ask how their "
        "day or week is going, or follow up on something from the memories "
        "or their recent messages — work, plans, people, rest, mood. Do NOT "
        "mention money, spending, budgets, or goals at all."
    ),
    "finance": (
        "This check-in is about their money: reference a memory, a recent "
        "purchase, a budget, or a goal and nudge one concrete next step."
    ),
    "mixed": (
        "Lead with something personal from the memories or recent messages, "
        "then at most one light money note if something in the context "
        "genuinely deserves it."
    ),
}


class _LLM(Protocol):
    async def chat(
        self, messages: list[dict[str, str]], **kwargs: Any
    ) -> str: ...


def threshold_warning(*, budget_status: dict, tone: str) -> str:
    b = budget_status.get("budget") or {}
    name = b.get("name", "a budget")
    spent = budget_status.get("spent", 0)
    amount = int(b.get("amount", 0))
    if budget_status.get("hard_limit"):
        opener = "Heads up — you crossed a hard limit."
    elif budget_status.get("warning"):
        opener = "Heads up — a budget is close to its limit."
    else:
        opener = "Budget update."
    body = f"{opener}\n- {name}: {spent:,} of {amount:,}"
    return _finish(body, tone)


def goal_celebration(*, goal: dict, tone: str) -> str:
    name = goal.get("name", "your goal")
    target = int(goal.get("targetAmount", 0))
    current = int(goal.get("currentAmount", 0))
    body = f"You hit your goal '{name}'. {current:,} of {target:,}. Bro, that's growth."
    return _finish(body, tone)


def weekly_review(*, summary: dict, tone: str, owner_name: str | None) -> str:
    income = int(summary.get("total_income", 0))
    expenses = int(summary.get("total_expenses", 0))
    net = int(summary.get("net", 0))
    name = f" {owner_name}" if owner_name else ""
    body = (
        f"Weekly wrap{name}.\n"
        f"- Income: {income:,}\n"
        f"- Expenses: {expenses:,}\n"
        f"- Net: {net:,}\n"
    )
    goals = summary.get("goals") or []
    if goals:
        bullets = "\n".join(
            f"  - {g.get('name','goal')}: {int(g.get('currentAmount',0)):,} of {int(g.get('targetAmount',0)):,}"
            for g in goals[:3]
        )
        body += f"\nGoals:\n{bullets}\n"
    return _finish(body, tone)


async def llm_checkin(
    llm: _LLM,
    *,
    context: dict[str, Any],
    tone: str,
    focus: str = "finance",
) -> str:
    """Generate a random check-in via the LLM. Returns '' on empty response.

    ``focus`` picks the topic: "personal" (life only, no money talk),
    "finance", or "mixed". LLM exceptions propagate so the caller
    (dispatcher) can decide whether to requeue or fail.
    """
    owner_name = (context.get("owner") or {}).get("displayName") or ""
    now_iso = context.get("now")
    if not now_iso:
        from datetime import datetime, timezone

        now_iso = datetime.now(timezone.utc).isoformat()
    user_payload = {
        "owner_name": owner_name,
        "tone": tone,
        "now": now_iso,
        "memories": context.get("memories", [])[:5],
        "recent_transactions": context.get("recent_transactions", [])[:5],
        "active_budgets": context.get("active_budgets", [])[:3],
        "active_goals": context.get("active_goals", [])[:3],
        "last_user_messages": context.get("last_user_messages", [])[:3],
    }
    focus_line = CHECKIN_FOCUS_INSTRUCTIONS.get(focus, CHECKIN_FOCUS_INSTRUCTIONS["finance"])
    import json

    raw = await llm.chat(
        [
            {"role": "system", "content": CHECKIN_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    f"Focus: {focus_line}\n\n"
                    "Generate a proactive check-in using this context:\n"
                    + json.dumps(user_payload, default=str)
                ),
            },
        ],
        temperature=0.8,
        max_tokens=180,
    )
    text = (raw or "").strip()
    if not text:
        return ""
    text = sanitize(text)
    text = enforce_never_target(text)
    return text


def _finish(body: str, tone: str) -> str:
    text = style(body, tone=tone, roast_level=2)
    text = sanitize(text)
    text = enforce_never_target(text)
    return text


__all__ = [
    "threshold_warning",
    "goal_celebration",
    "weekly_review",
    "llm_checkin",
]
