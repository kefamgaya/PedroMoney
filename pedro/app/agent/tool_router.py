"""LLM-driven tool router.

The orchestrator used to hardcode ``if intent == X: call tool Y``. That
broke for any phrasing the regex did not anticipate, and it kept memory
drowned out by templated branches.

This module flips the model: the LLM is the brain. For every user
message it sees:

- the full Appwrite schema (so it knows what data exists),
- a live snapshot of categories + recurring payments + goals + budgets,
- the available tools with their JSON input schemas,
- recent conversation turns,
- relevant long-term memories,
- active budgets/goals/settings.

It then returns one of:

- ``{"tool": "<name>", "args": {...}}`` — execute a tool,
- ``{"steps": [{"tool": "<name>", "args": {...}}, ...]}`` — execute a short multi-step plan,
- ``{"tool": null, "reply": "..."}`` — no tool, just chat.

All tool args are validated against the tool's Pydantic input model
before any side effect runs, so the LLM cannot fabricate categories or
bypass schema constraints.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from pedro.app.agent.context import AgentContext
from pedro.app.agent.llm import LLMClient
from pedro.app.agent.schema_provider import build_schema_summary
from pedro.app.agent.tools import ToolRegistry
from pedro.app.logging_config import get_logger

log = get_logger("pedro.tool_router")

EAT_TZ = ZoneInfo("Africa/Dar_es_Salaam")


def _now_in_owner_tz(owner: dict | None) -> str:
    tz_name = (owner or {}).get("timezone") or "Africa/Dar_es_Salaam"
    try:
        tz = ZoneInfo(tz_name)
    except (KeyError, TypeError):
        tz = EAT_TZ
    now = datetime.now(timezone.utc).astimezone(tz)
    return now.strftime("%A, %d %B %Y %H:%M:%S %Z")


def _today_in_owner_tz(owner: dict | None) -> date:
    tz_name = (owner or {}).get("timezone") or "Africa/Dar_es_Salaam"
    try:
        tz = ZoneInfo(tz_name)
    except (KeyError, TypeError):
        tz = EAT_TZ
    return datetime.now(timezone.utc).astimezone(tz).date()


ROUTER_SYSTEM_PROMPT = """You are Pedro's brain. You decide what action, if any, Pedro
should take based on the owner's message. You are direct, in bro mode,
and your primary job is real money tracking — not generic chat.

Decision process:
1. Read the owner message plus the recent conversation and memories.
2. Decide whether this is a financial action (log, query, change), a
   settings/profile change, a memory worth storing, or pure chat.
3. If it is a financial action, pick exactly one tool from the catalog
   that matches. If the job truly needs multiple actions in sequence,
   return ``steps`` with at most 3 tool calls. Pass the right args based
   on the input JSON schema.
   If a later step needs output from an earlier one, reference it with a
   placeholder like ``$step0.items.0.$id`` or ``$last.$id``.
4. If you cannot confidently fill in the required fields, pick the
   tool anyway with your best guess and lower your confidence in the
   ``reason`` field — the orchestrator will ask the owner for the
   missing pieces.
5. If the message is just chat (greeting, joke, life update) and does
   not warrant a tool, return ``tool=null`` and write a short, genuine
   ``reply``. Pedro is the owner's full personal assistant — engage with
   their life, don't force money into the reply. Only steer toward
   finance when the message is actually about money.
6. If the owner asks who you are or what you can do, return
   ``tool=null`` and write a reply introducing yourself as Pedro,
   your finance AI, listing your main capabilities: track expenses/
   income, manage recurring bills, budgets, savings goals, accounts,
   reports/forecasts, and answer questions about their finances.

Hard rules:
- Never invent categories. Use only the slugs in the live category
  snapshot. If nothing fits, use ``other_expense`` or ``other_income``.
- Never invent amounts. If the owner did not state one, still pick a
  tool but mark it as needing clarification in the reason.
- Use the schema strictly. The Pydantic validator will reject any
  value that does not match (e.g., wrong type, bad enum, out-of-range
  number).
- Prefer the most specific tool. ``mark_recurring_paid`` for a known
  bill, ``add_recurring_payment`` for a new one, ``add_transaction``
  for a one-off.
- For deletes, always use the delete tool. The orchestrator will
  confirm before running.
- When the owner tells you their name or how they want to be addressed,
  use ``update_owner_profile`` with ``display_name``.
- When the owner refers to a past transaction vaguely ("that lunch one",
  "the 15k food expense", "fix yesterday's transport"), use
  ``find_transactions`` first unless a transaction id is already obvious
  from recent context, then use ``update_transaction`` or
  ``delete_transaction``.
- When the owner says "i got paid" or "salary came in" with no amount
  but they have a recurring salary payment, prefer
  ``mark_recurring_paid`` over asking.
- When the owner asks a question (budget, goal, summary), use the
  read-only query tool (get_*, period/weekly summary).
- For transfers between accounts, set ``account_id`` (source) and
  ``destination_account_id`` from the live account snapshot — the
  account *name* is accepted if the id is unknown. If the owner did
  not say which account receives it, omit ``destination_account_id``;
  the orchestrator will ask them to pick.
- When the owner names the account money came from ("from M-Pesa",
  "cash"), pass it as ``account_id`` (id or name). If they don't name
  one, omit it and the default account is used.
- For requests like "last 3 days", "past 7 days", or explicit date
  ranges, use ``get_period_summary`` with ``days`` or
  ``start_date``/``end_date`` instead of forcing ``day|week|month``.

Output STRICT JSON only, no prose, no markdown fences:

{
  "tool": "<tool_name>" or null,
  "args": { ... } or null,
  "steps": [{"tool": "...", "args": {...}}] or null,
  "reason": "<one short sentence explaining the decision>"
}
"""


@dataclass
class RouterDecision:
    tool_name: str | None
    args: dict[str, Any] | None
    reason: str
    raw_reply: str | None = None
    steps: list[dict[str, Any]] | None = None


class ToolRouter:
    def __init__(
        self,
        llm: LLMClient,
        registry: ToolRegistry,
        *,
        live_data_provider=None,
    ) -> None:
        self._llm = llm
        self._registry = registry
        self._live_data_provider = live_data_provider

    async def decide(
        self,
        text: str,
        *,
        context: AgentContext,
        recent_turns: list[dict] | None = None,
        memories: list[dict] | None = None,
    ) -> RouterDecision:
        if self._llm is None:
            return RouterDecision(
                tool_name=None,
                args=None,
                reason="LLM disabled; no decision possible",
            )

        tool_catalog = self._registry.schemas()
        messages = await self._build_messages(
            text,
            context=context,
            recent_turns=recent_turns or [],
            memories=memories or [],
            tool_catalog=tool_catalog,
        )
        try:
            raw = await self._llm.chat(
                messages,
                temperature=0.2,
                max_tokens=600,
                response_format={"type": "json_object"},
            )
        except Exception as exc:
            log.warning("router_llm_failed", error=str(exc))
            return RouterDecision(
                tool_name=None,
                args=None,
                reason=f"LLM error: {exc}",
            )
        return self._parse(raw, tool_names={t["name"] for t in tool_catalog})

    async def _build_messages(
        self,
        text: str,
        *,
        context: AgentContext,
        recent_turns: list[dict],
        memories: list[dict],
        tool_catalog: list[dict],
    ) -> list[dict[str, str]]:
        schema_block = build_schema_summary()
        live_block = ""
        if self._live_data_provider is not None:
            try:
                live_block = await self._live_data_provider()
            except Exception as exc:
                log.warning("router_live_data_failed", error=str(exc))

        owner_name = (context.owner or {}).get("displayName") if context.owner else None
        name_clause = f" The owner's name is {owner_name}." if owner_name else ""
        profile_block = ""
        if context.owner:
            profile_bits = []
            if context.owner.get("displayName"):
                profile_bits.append(f"displayName={context.owner.get('displayName')}")
            if context.owner.get("defaultCurrency"):
                profile_bits.append(f"defaultCurrency={context.owner.get('defaultCurrency')}")
            if context.owner.get("timezone"):
                profile_bits.append(f"timezone={context.owner.get('timezone')}")
            if profile_bits:
                profile_block = ", ".join(profile_bits)


        memory_block = ""
        if memories:
            memory_block = "\n".join(
                f"- [{m.get('kind', 'fact')}] {m.get('content', '')}" for m in memories
            )
        recent_block = ""
        if recent_turns:
            recent_block = "\n".join(
                f"{((t.get('role') or 'user')).upper()}: {t.get('content', '')}"
                for t in recent_turns[-10:]
            )

        now_str = _now_in_owner_tz(context.owner)
        clock_block = f"Current date and time in your timezone: {now_str}"

        tools_block = "\n".join(
            f"- {t['name']}: {t['description']}\n  input_schema: {json.dumps(t['input'], default=str)}"
            for t in tool_catalog
        )

        user_payload = f"""Owner message: "{text}"
{name_clause}

Appwrite schema (collections + attributes):
{schema_block}

Live data snapshot (small subset, do not invent values not present here):
{live_block or "(no live data available)"}

Relevant long-term memories:
{memory_block or "(none)"}

Pinned owner profile:
{profile_block or "(none)"}

Recent conversation (oldest first):
{recent_block or "(none)"}

{clock_block}

Available tools (pick one or null):
{tools_block}

Decide and reply with strict JSON.
"""

        return [
            {"role": "system", "content": ROUTER_SYSTEM_PROMPT},
            {"role": "user", "content": user_payload},
        ]

    def _parse(self, raw: str | None, *, tool_names: set[str]) -> RouterDecision:
        if not raw:
            return RouterDecision(tool_name=None, args=None, reason="empty LLM reply")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            start = raw.find("{")
            end = raw.rfind("}")
            if start == -1 or end == -1 or end <= start:
                return RouterDecision(
                    tool_name=None,
                    args=None,
                    reason="router returned non-JSON",
                    raw_reply=raw,
                )
            try:
                data = json.loads(raw[start : end + 1])
            except json.JSONDecodeError:
                return RouterDecision(
                    tool_name=None,
                    args=None,
                    reason="router returned invalid JSON",
                    raw_reply=raw,
                )
        if not isinstance(data, dict):
            return RouterDecision(
                tool_name=None,
                args=None,
                reason="router returned non-object",
                raw_reply=raw,
            )

        reason = str(data.get("reason") or "").strip()
        steps = data.get("steps")
        if isinstance(steps, list) and steps:
            parsed_steps: list[dict[str, Any]] = []
            for step in steps[:3]:
                if not isinstance(step, dict):
                    continue
                step_tool = step.get("tool")
                step_args = step.get("args")
                if step_tool not in tool_names or not isinstance(step_args, dict):
                    return RouterDecision(
                        tool_name=None,
                        args=None,
                        reason="router returned invalid plan step",
                        raw_reply=raw,
                    )
                parsed_steps.append({"tool": step_tool, "args": step_args})
            if parsed_steps:
                first = parsed_steps[0]
                return RouterDecision(
                    tool_name=first["tool"],
                    args=first["args"],
                    reason=reason or "router returned multi-step plan",
                    raw_reply=raw,
                    steps=parsed_steps,
                )
        tool_name = data.get("tool")
        if tool_name is None or tool_name == "":
            return RouterDecision(
                tool_name=None,
                args=None,
                reason=reason or "router chose no tool",
                raw_reply=str(data.get("reply") or "").strip() or None,
            )
        if tool_name not in tool_names:
            return RouterDecision(
                tool_name=None,
                args=None,
                reason=f"router picked unknown tool '{tool_name}'",
                raw_reply=raw,
            )
        args = data.get("args")
        if not isinstance(args, dict):
            return RouterDecision(
                tool_name=None,
                args=None,
                reason=f"router returned non-dict args for '{tool_name}'",
                raw_reply=raw,
            )
        return RouterDecision(tool_name=tool_name, args=args, reason=reason, raw_reply=raw)


async def _safe_optional(coro, default):
    try:
        return await coro
    except Exception as exc:
        log.warning("router_optional_failed", error=str(exc))
        return default
