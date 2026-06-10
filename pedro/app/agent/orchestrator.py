import json
import re
from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from pedro.app.agent.context import AgentContext, ContextLoader, EventLogger, Memory
from pedro.app.agent.extraction import CATEGORY_KEYWORDS, extract_transaction
from pedro.app.agent.intents import Intent
from pedro.app.agent.llm import LLMClient
from pedro.app.agent.personality import style
from pedro.app.agent.prompts import build_personality_system_prompt
from pedro.app.agent.response import format_find_transactions
from pedro.app.agent.safety import (
    enforce_never_target,
    sanitize,
    validate_financial_policy,
)
from pedro.app.agent.tool_router import RouterDecision, ToolRouter
from pedro.app.agent.tools import AccountChoiceNeeded, ToolRegistry
from pedro.app.logging_config import get_logger

if TYPE_CHECKING:
    from pedro.app.agent.memory_extractor import MemoryExtractor

log = get_logger("pedro.agent")

# Exchanges (user + assistant turns) kept in process memory for context.
TURN_BUFFER_SIZE = 20

# Destructive tools that must never run without an explicit owner yes/no.
DESTRUCTIVE_TOOLS = {
    "delete_transaction",
    "delete_goal",
    "delete_recurring_payment",
    "delete_budget",
    "delete_account",
    "delete_correction_rule",
}


@dataclass
class AgentResponse:
    text: str
    intent: Intent
    tool_calls: list[dict] = field(default_factory=list)
    tool_results: list[dict] = field(default_factory=list)
    source: str = "template"


class Orchestrator:
    """The LLM-driven orchestrator.

    Pedro is finance-first. The LLM is the brain: for every message it
    decides whether to call a tool, which one, and with what args. The
    hardcoded intent branches are gone — the router + tools cover it.
    """

    def __init__(
        self,
        context_loader: ContextLoader,
        tools: ToolRegistry,
        memory: Memory,
        event_logger: EventLogger,
        router: ToolRouter,
        llm: LLMClient | None = None,
        memory_extractor: "MemoryExtractor | None" = None,
    ) -> None:
        self._context = context_loader
        self._tools = tools
        self._memory = memory
        self._events = event_logger
        self._router = router
        self._llm = llm
        self._extractor = memory_extractor
        self._pending_action: dict[str, Any] | None = None
        # In-process short-term memory. The vector store is the durable
        # layer, but a fetch miss there must never make message 2 forget
        # message 1 — every exchange lands here first.
        self._turn_buffer: deque[dict] = deque(maxlen=TURN_BUFFER_SIZE)

    async def handle(self, text: str, *, update_id: str | None = None) -> AgentResponse:
        normalized = text.strip()
        if not normalized:
            return AgentResponse(text="", intent=Intent.UNKNOWN)
        response = await self._handle_message(normalized, update_id=update_id)
        await self._remember_exchange(normalized, response, update_id=update_id)
        return response

    async def _handle_message(
        self, normalized: str, *, update_id: str | None = None
    ) -> AgentResponse:
        pending = await self._consume_pending_action(normalized)
        if pending is not None:
            return pending

        context = await self._context.load()
        recent_turns = self._merged_recent_turns(context.recent_turns)

        memories: list[dict] = []
        try:
            memories = await self._memory.recall(normalized, top_k=5)
        except Exception as exc:
            log.warning("memory_recall_failed", error=str(exc))

        decision = await self._router.decide(
            normalized,
            context=context,
            recent_turns=recent_turns,
            memories=memories,
        )

        intent_label = Intent.BESTIE_CHAT.value
        tool_calls: list[dict] = []
        tool_results: list[dict] = []
        tool_result_payload: dict | None = None
        base_text: str | None = None

        if decision.tool_name is not None and decision.args is not None:
            plan_steps = decision.steps or [{"tool": decision.tool_name, "args": decision.args}]
            for idx, step in enumerate(plan_steps):
                step_name = step["tool"]
                step_args = _resolve_plan_args(step["args"], tool_results)
                intent_label = self._intent_for_tool(step_name)

                # Confirmation gate for destructive operations
                if step_name in DESTRUCTIVE_TOOLS:
                    formatter = _TOOL_TO_FORMATTER.get(step_name)
                    self._pending_action = {
                        "tool_name": step_name,
                        "payload": step_args,
                        "intent": self._safe_intent(intent_label),
                        "formatter": formatter,
                    }
                    return AgentResponse(
                        text="Delete this record? Say 'yes' to confirm or 'no' to cancel, bro.",
                        intent=self._safe_intent(intent_label),
                        source="template",
                    )

                try:
                    result = await self._safe_call(step_name, step_args)
                except AccountChoiceNeeded as need:
                    self._pending_action = {
                        "mode": "pick_account",
                        "tool_name": step_name,
                        "payload": step_args,
                        "field": need.field,
                        "candidates": need.candidates,
                        "intent": self._safe_intent(intent_label),
                        "formatter": _TOOL_TO_FORMATTER.get(step_name),
                    }
                    return AgentResponse(
                        text=_account_selection_prompt(need),
                        intent=self._safe_intent(intent_label),
                        source="template",
                    )
                except Exception as exc:
                    log.error(
                        "tool_call_failed",
                        tool=step_name,
                        error=str(exc),
                    )
                    base_text = _tool_failure_reply(exc)
                    intent_label = Intent.UNKNOWN.value
                    break

                if len(plan_steps) == 1:
                    follow_up = self._maybe_prepare_transaction_follow_up(
                        text=normalized,
                        tool_name=step_name,
                        result=result,
                    )
                    if follow_up is not None:
                        return follow_up

                tool_calls.append({"name": step_name, "args": step_args})
                tool_results.append({"name": step_name, "result": result})
                tool_result_payload = result
                base_text = self._format_tool_response(step_name, result)
        else:
            base_text = decision.raw_reply or _bro_fallback_reply(normalized)

        reply, used_llm = await self._craft_reply(
            text=normalized,
            intent_label=intent_label,
            tool_result=tool_result_payload,
            context=context,
            base_text=base_text or "",
            tool_name=decision.tool_name,
            reason=decision.reason,
            recent_turns=recent_turns,
            memories=memories,
        )

        await self._persist_event(
            intent=intent_label,
            text=normalized,
            reply=reply,
            tool_calls=tool_calls,
            update_id=update_id,
        )

        source = "llm" if used_llm else "template"
        intent_enum = self._safe_intent(intent_label)
        return AgentResponse(
            text=reply,
            intent=intent_enum,
            tool_calls=tool_calls,
            tool_results=tool_results,
            source=source,
        )

    @staticmethod
    def _intent_for_tool(tool_name: str) -> str:
        mapping = {
            "add_transaction": Intent.ADD_TRANSACTION.value,
            "add_recurring_payment": Intent.ADD_RECURRING_PAYMENT.value,
            "list_recurring_payments": Intent.LIST_RECURRING_PAYMENTS.value,
            "mark_recurring_paid": Intent.MARK_RECURRING_PAID.value,
            "delete_recurring_payment": Intent.DELETE_RECURRING_PAYMENT.value,
            "update_owner_profile": Intent.UPDATE_OWNER_PROFILE.value,
            "find_transactions": Intent.CORRECTION.value,
            "create_goal": Intent.CREATE_GOAL.value,
            "update_goal_progress": Intent.UPDATE_GOAL_PROGRESS.value,
            "update_transaction": Intent.CORRECTION.value,
            "delete_goal": Intent.DELETE_GOAL.value,
            "get_goal_status": Intent.GOAL_STATUS.value,
            "delete_transaction": Intent.DELETE_TRANSACTION.value,
            "get_budget_status": Intent.ASK_BUDGET.value,
            "get_weekly_summary": Intent.WEEKLY_REVIEW.value,
            "get_period_summary": Intent.PERIOD_SUMMARY.value,
            "compare_period_summary": Intent.COMPARE_SUMMARY.value,
            "get_spending_anomalies": Intent.SPENDING_ANOMALIES.value,
            "get_cashflow_forecast": Intent.CASHFLOW_FORECAST.value,
            "create_account": Intent.CREATE_ACCOUNT.value,
            "create_budget": Intent.CREATE_BUDGET.value,
            "update_budget": Intent.UPDATE_BUDGET.value,
            "delete_budget": Intent.DELETE_BUDGET.value,
            "create_category": Intent.CREATE_CATEGORY.value,
            "list_categories": Intent.LIST_CATEGORIES.value,
            "delete_account": Intent.DELETE_ACCOUNT.value,
            "list_correction_rules": Intent.LIST_CORRECTION_RULES.value,
            "delete_correction_rule": Intent.DELETE_CORRECTION_RULE.value,
            "update_recurring_payment": Intent.UPDATE_RECURRING_PAYMENT.value,
            "remember_fact": Intent.STORE_MEMORY.value,
            "list_accounts": Intent.LIST_ACCOUNTS.value,
            "get_account_balances": Intent.ACCOUNT_BALANCES.value,
            "reconcile_account": Intent.RECONCILE_ACCOUNT.value,
            "update_settings": Intent.UPDATE_SETTINGS.value,
        }
        return mapping.get(tool_name, Intent.UNKNOWN.value)

    @staticmethod
    def _safe_intent(label: str) -> Intent:
        try:
            return Intent(label)
        except ValueError:
            return Intent.UNKNOWN

    def _merged_recent_turns(self, persisted: list[dict]) -> list[dict]:
        """Conversation history for this message, oldest first.

        The in-process buffer is authoritative once warm; it's seeded from
        the vector store on the first message so context survives restarts.
        """
        if not self._turn_buffer and persisted:
            for turn in persisted[-TURN_BUFFER_SIZE:]:
                self._turn_buffer.append(dict(turn))
        return list(self._turn_buffer)

    async def _remember_exchange(
        self,
        user_text: str,
        response: AgentResponse,
        *,
        update_id: str | None = None,
    ) -> None:
        """Record this exchange everywhere conversation memory lives.

        Runs for every reply — including confirmation prompts and account
        picks — so a follow-up message always sees what was just said.
        """
        if not response.text:
            return
        intent_label = response.intent.value
        now = datetime.now(timezone.utc).isoformat()
        self._turn_buffer.append(
            {"role": "user", "content": user_text, "intent": intent_label, "created_at": now}
        )
        self._turn_buffer.append(
            {
                "role": "assistant",
                "content": response.text,
                "intent": intent_label,
                "created_at": now,
            }
        )
        await self._store_turns(
            user_text=user_text,
            assistant_text=response.text,
            intent_label=intent_label,
            update_id=update_id,
        )
        if self._extractor is not None and not _is_trivial_message(user_text):
            try:
                await self._extractor.extract_and_store(
                    user_text,
                    intent=intent_label,
                    source_event_id=update_id,
                    store_turn=False,
                )
            except Exception as exc:
                log.warning("memory_extract_failed", error=str(exc))

    async def _safe_call(self, name: str, args: dict) -> dict:
        return await self._tools.call(name, args)

    def _format_tool_response(self, tool_name: str, result: dict | None) -> str:
        if not result:
            return "Done."
        formatter_name = _TOOL_TO_FORMATTER.get(tool_name)
        if formatter_name is None:
            return _short_json(result)
        formatter = _FORMATTERS_BY_NAME.get(formatter_name)
        if formatter is None:
            return _short_json(result)
        return formatter(result)

    async def _craft_reply(
        self,
        *,
        text: str,
        intent_label: str,
        tool_result: dict | None,
        context: AgentContext,
        base_text: str,
        tool_name: str | None,
        reason: str,
        recent_turns: list[dict] | None = None,
        memories: list[dict] | None = None,
    ) -> tuple[str, bool]:
        if self._llm is None:
            return self._template_reply(
                base_text=base_text,
                context=context,
                intent_label=intent_label,
            ), False
        try:
            tone = _normalize_tone(context.settings.get("tone"))
            roast_level = int(context.settings.get("roastLevel", 3))
            roast_enabled = bool(context.settings.get("roastEnabled", True))
            owner_name = (context.owner or {}).get("displayName") if context.owner else None
            system = build_personality_system_prompt(
                tone=tone,
                roast_level=roast_level,
                roast_enabled=roast_enabled,
                owner_name=owner_name,
            )
            user_content = f'User said: "{text}"\nIntent: {intent_label}'
            if tool_name:
                user_content += f"\nTool used: {tool_name}"
            if reason:
                user_content += f"\nRouter reason: {reason}"
            if tool_result is not None:
                user_content += (
                    "\n\nTool result (use these values exactly):\n"
                    + json.dumps(tool_result, indent=2, default=str)
                )

            if recent_turns:
                convo = "\n".join(
                    f"{(t.get('role') or 'user').upper()}: {t.get('content', '')}"
                    for t in recent_turns[-8:]
                )
                user_content += (
                    "\n\nRecent conversation (oldest first) — keep continuity with it "
                    "and resolve references like 'that' or 'the last one' from here:\n"
                    + convo
                )
            if memories:
                mem_block = "\n".join(
                    f"- {m.get('content', '')}" for m in memories[:5] if m.get("content")
                )
                if mem_block:
                    user_content += "\n\nRelevant things you know about the owner:\n" + mem_block

            if context.owner:
                owner_lines = []
                if context.owner.get("displayName"):
                    owner_lines.append(f"displayName={context.owner.get('displayName')}")
                if context.owner.get("defaultCurrency"):
                    owner_lines.append(f"defaultCurrency={context.owner.get('defaultCurrency')}")
                if context.owner.get("timezone"):
                    owner_lines.append(f"timezone={context.owner.get('timezone')}")
                if owner_lines:
                    user_content += "\n\nPinned owner profile:\n- " + "\n- ".join(owner_lines)
            tz_name = (context.owner or {}).get("timezone") or "Africa/Dar_es_Salaam"
            try:
                tz = ZoneInfo(tz_name)
            except (KeyError, TypeError):
                tz = ZoneInfo("Africa/Dar_es_Salaam")
            now_local = datetime.now(timezone.utc).astimezone(tz)
            user_content += (
                f"\n\nCurrent date/time in your timezone: "
                f"{now_local.strftime('%A, %d %B %Y %H:%M:%S %Z')}"
            )
            messages = [
                {"role": "system", "content": system},
                {"role": "user", "content": user_content},
            ]
            reply = await self._llm.chat(messages, temperature=0.7, max_tokens=400)
            if reply and reply.strip():
                return self._finalize(reply.strip(), context), True
        except Exception as exc:
            log.warning("llm_craft_failed", error=str(exc))
        return self._template_reply(
            base_text=base_text,
            context=context,
            intent_label=intent_label,
        ), False

    def _template_reply(
        self,
        *,
        base_text: str,
        context: AgentContext,
        intent_label: str,
    ) -> str:
        tone = _normalize_tone(context.settings.get("tone"))
        roast_level = int(context.settings.get("roastLevel", 3))
        roast_enabled = bool(context.settings.get("roastEnabled", True))
        from pedro.app.agent.personality import should_roast

        if roast_enabled and intent_label in {
            Intent.ADD_TRANSACTION.value,
            Intent.ADD_RECURRING_PAYMENT.value,
        }:
            return self._finalize(
                style(base_text, tone="roast", roast_level=roast_level),
                context,
            )
        return self._finalize(
            style(base_text, tone=tone, roast_level=roast_level),
            context,
        )

    def _finalize(self, text: str, context: AgentContext) -> str:
        text = sanitize(text)
        text = enforce_never_target(text)
        issues = validate_financial_policy(text)
        if issues:
            # Soft flags (e.g. investment chatter) are logged for review;
            # hard phrases were already stripped by sanitize().
            log.warning("policy_issues", issues=issues)
        return text

    async def _persist_event(
        self,
        *,
        intent: str,
        text: str,
        reply: str,
        tool_calls: list[dict],
        update_id: str | None,
    ) -> None:
        try:
            await self._events.log(
                intent=intent,
                user_message=text,
                assistant_message=reply,
                tool_calls=tool_calls,
                update_id=update_id,
            )
        except Exception as exc:
            log.warning("event_log_failed", error=str(exc))

    async def _store_turns(
        self,
        *,
        user_text: str,
        assistant_text: str,
        intent_label: str,
        update_id: str | None,
    ) -> None:
        try:
            await self._memory.add_turn(
                user_text,
                role="user",
                intent=intent_label,
                source_event_id=update_id,
            )
            await self._memory.add_turn(
                assistant_text,
                role="assistant",
                intent=intent_label,
                source_event_id=update_id,
            )
        except Exception as exc:
            log.warning("memory_turn_store_failed", error=str(exc))

    async def _consume_pending_action(self, text: str) -> AgentResponse | None:
        if self._pending_action is None:
            return None
        mode = self._pending_action.get("mode")
        if mode == "pick_account":
            if _is_confirm_no(text):
                self._pending_action = None
                return AgentResponse(
                    text="Cool, I canceled that, bro.",
                    intent=Intent.UNKNOWN,
                    source="template",
                )
            choice = _select_account_candidate(text, self._pending_action.get("candidates", []))
            if choice is None:
                # Owner moved on — drop the pending transaction and
                # process this message normally.
                self._pending_action = None
                return None
            pending = self._pending_action
            self._pending_action = None
            payload = {**pending["payload"], pending["field"]: choice["$id"]}
            try:
                result = await self._safe_call(pending["tool_name"], payload)
            except Exception as exc:
                log.error(
                    "pending_account_pick_failed",
                    tool_name=pending["tool_name"],
                    error=str(exc),
                )
                return AgentResponse(
                    text=_tool_failure_reply(exc),
                    intent=pending["intent"],
                    source="template",
                )
            formatter = _FORMATTERS_BY_NAME.get(pending.get("formatter") or "", _format_default)
            return AgentResponse(
                text=formatter(result) if result else "Done.",
                intent=pending["intent"],
                tool_calls=[{"name": pending["tool_name"], "args": payload}],
                tool_results=[{"name": pending["tool_name"], "result": result}],
                source="template",
            )
        if mode == "pick_transaction":
            if _is_confirm_no(text):
                self._pending_action = None
                return AgentResponse(
                    text="Cool, I canceled that, bro.",
                    intent=Intent.UNKNOWN,
                    source="template",
                )
            choice = _select_transaction_candidate(text, self._pending_action.get("candidates", []))
            if choice is None:
                # Anything that isn't a candidate number/id means the owner
                # moved on — drop the pending pick so it can't fire later,
                # then process this message normally.
                self._pending_action = None
                return None
            pending = self._pending_action
            self._pending_action = None
            next_tool = pending.get("next_tool")
            if next_tool == "delete_transaction":
                self._pending_action = {
                    "tool_name": "delete_transaction",
                    "payload": {"document_id": choice["$id"]},
                    "intent": Intent.DELETE_TRANSACTION,
                    "formatter": "delete_transaction",
                }
                return AgentResponse(
                    text=_confirm_delete_transaction(choice),
                    intent=Intent.DELETE_TRANSACTION,
                    source="template",
                )
            if next_tool == "update_transaction":
                update_payload = {"document_id": choice["$id"], **pending.get("update_payload", {})}
                self._pending_action = {
                    "tool_name": "update_transaction",
                    "payload": update_payload,
                    "intent": Intent.CORRECTION,
                    "formatter": "update_transaction",
                }
                return AgentResponse(
                    text=_confirm_update_transaction(choice, pending.get("update_payload", {})),
                    intent=Intent.CORRECTION,
                    source="template",
                )
            return AgentResponse(
                text=_describe_transaction(choice),
                intent=pending.get("intent", Intent.UNKNOWN),
                source="template",
            )
        if _is_confirm_no(text):
            self._pending_action = None
            return AgentResponse(
                text="Cool, I canceled that delete, bro.",
                intent=Intent.UNKNOWN,
                source="template",
            )
        if not _is_confirm_yes(text):
            # The owner replied with something else entirely — treat it as
            # an implicit cancel. Keeping the pending action alive would let
            # an unrelated "yes" much later fire a stale delete.
            self._pending_action = None
            return None
        pending = self._pending_action
        self._pending_action = None
        try:
            result = await self._safe_call(pending["tool_name"], pending["payload"])
        except Exception as exc:
            log.error(
                "pending_action_failed", tool_name=pending["tool_name"], error=str(exc)
            )
            return AgentResponse(
                text=_tool_failure_reply(exc),
                intent=pending["intent"],
                source="template",
            )
        formatter = _FORMATTERS_BY_NAME.get(pending.get("formatter") or "", _format_default)
        return AgentResponse(
            text=formatter(result) if result else "Done.",
            intent=pending["intent"],
            tool_calls=[{"name": pending["tool_name"], "args": pending["payload"]}],
            tool_results=[{"name": pending["tool_name"], "result": result}],
            source="template",
        )

    def _maybe_prepare_transaction_follow_up(
        self,
        *,
        text: str,
        tool_name: str,
        result: dict,
    ) -> AgentResponse | None:
        if tool_name != "find_transactions":
            return None
        items = result.get("items", []) if isinstance(result, dict) else []
        if not items:
            return None
        next_tool = _infer_transaction_follow_up_tool(text)
        if next_tool is None:
            return None
        if next_tool == "update_transaction":
            update_payload = _extract_transaction_update_payload(text)
            if not update_payload:
                return None
        else:
            update_payload = None
        if len(items) == 1:
            item = items[0]
            if next_tool == "delete_transaction":
                self._pending_action = {
                    "tool_name": "delete_transaction",
                    "payload": {"document_id": item["$id"]},
                    "intent": Intent.DELETE_TRANSACTION,
                    "formatter": "delete_transaction",
                }
                return AgentResponse(
                    text=_confirm_delete_transaction(item),
                    intent=Intent.DELETE_TRANSACTION,
                    source="template",
                )
            self._pending_action = {
                "tool_name": "update_transaction",
                "payload": {"document_id": item["$id"], **(update_payload or {})},
                "intent": Intent.CORRECTION,
                "formatter": "update_transaction",
            }
            return AgentResponse(
                text=_confirm_update_transaction(item, update_payload or {}),
                intent=Intent.CORRECTION,
                source="template",
            )
        self._pending_action = {
            "mode": "pick_transaction",
            "next_tool": next_tool,
            "candidates": items[:5],
            "intent": Intent.DELETE_TRANSACTION if next_tool == "delete_transaction" else Intent.CORRECTION,
            "update_payload": update_payload,
        }
        return AgentResponse(
            text=_candidate_selection_prompt(items[:5], next_tool),
            intent=self._pending_action["intent"],
            source="template",
        )


def _format_delete_recurring_payment(result: dict | None) -> str:
    if not result:
        return "Done."
    return f"Deleted recurring payment: {result.get('name', '')}."


def _candidate_selection_prompt(items: list[dict], next_tool: str) -> str:
    action = "delete" if next_tool == "delete_transaction" else "update"
    lines = [f"I found a few matches. Reply with the number of the transaction to {action}, bro:"]
    for idx, item in enumerate(items, start=1):
        lines.append(f"{idx}. {_describe_transaction(item)}")
    return "\n".join(lines)


def _describe_transaction(item: dict) -> str:
    amount = int(item.get("amount", 0))
    currency = item.get("currency", "TZS")
    category = item.get("categoryId", "unknown")
    merchant = item.get("merchant") or ""
    date_text = str(item.get("date", ""))[:10]
    merchant_text = f" at {merchant}" if merchant else ""
    return f"{item.get('$id')}: {amount:,} {currency} on {category}{merchant_text} ({date_text})"


def _confirm_delete_transaction(item: dict) -> str:
    return f"Delete {_describe_transaction(item)}? Say 'yes' to confirm or 'no' to cancel, bro."


def _confirm_update_transaction(item: dict, payload: dict[str, Any]) -> str:
    changes = []
    if payload.get("amount") is not None:
        changes.append(f"amount {int(payload['amount']):,}")
    if payload.get("category"):
        changes.append(f"category {payload['category']}")
    if payload.get("type"):
        changes.append(f"type {payload['type']}")
    if payload.get("merchant"):
        changes.append(f"merchant {payload['merchant']}")
    if payload.get("date"):
        changes.append(f"date {str(payload['date'])[:10]}")
    change_text = ", ".join(changes) or "those changes"
    return f"Update {_describe_transaction(item)} to {change_text}? Say 'yes' to confirm or 'no' to cancel, bro."


def _infer_transaction_follow_up_tool(text: str) -> str | None:
    lowered = text.lower()
    if any(token in lowered for token in ("delete", "remove", "erase", "undo that expense")):
        return "delete_transaction"
    if any(token in lowered for token in ("actually", "correction", "fix", "change", "should be", "it was")):
        return "update_transaction"
    return None


def _extract_transaction_update_payload(text: str) -> dict[str, Any]:
    lowered = text.lower()
    extracted = extract_transaction(
        text,
        known_categories=list(CATEGORY_KEYWORDS.keys()),
        today=date.today(),
    )
    payload: dict[str, Any] = {}
    amount_match = re.search(r"(\d+(?:\.\d+)?)\s*([kKmMbB]?)\b", text)
    if amount_match is not None:
        payload["amount"] = extracted.amount
    if extracted.category not in {"other_expense", "other_income"}:
        payload["category"] = extracted.category
    if any(token in lowered for token in ("income", "got paid", "salary", "refund", "bonus")):
        payload["type"] = "income"
    elif any(token in lowered for token in ("expense", "spent", "paid", "bought")):
        payload["type"] = "expense"
    if extracted.merchant:
        payload["merchant"] = extracted.merchant
    if any(token in lowered for token in ("today", "yesterday", "tomorrow")):
        payload["date"] = extracted.date.isoformat()
    return payload


def _account_selection_prompt(need: AccountChoiceNeeded) -> str:
    lines = [f"{need.question} Reply with the number or the account name, bro:"]
    for idx, account in enumerate(need.candidates, start=1):
        name = account.get("name", "Account")
        kind = account.get("type", "")
        currency = account.get("currency", "TZS")
        kind_text = f" ({kind}, {currency})" if kind else f" ({currency})"
        lines.append(f"{idx}. {name}{kind_text}")
    return "\n".join(lines)


def _select_account_candidate(text: str, candidates: list[dict]) -> dict | None:
    lowered = text.strip().lower()
    if lowered.isdigit():
        idx = int(lowered) - 1
        if 0 <= idx < len(candidates):
            return candidates[idx]
        return None
    for account in candidates:
        if lowered == str(account.get("$id", "")).lower():
            return account
    exact = [
        a for a in candidates
        if str(a.get("name", "")).strip().lower() == lowered
    ]
    if len(exact) == 1:
        return exact[0]
    partial = [a for a in candidates if lowered in str(a.get("name", "")).lower()]
    if len(partial) == 1:
        return partial[0]
    return None


def _select_transaction_candidate(text: str, candidates: list[dict]) -> dict | None:
    lowered = text.strip().lower()
    if lowered.isdigit():
        idx = int(lowered) - 1
        if 0 <= idx < len(candidates):
            return candidates[idx]
    for item in candidates:
        if lowered == str(item.get("$id", "")).lower():
            return item
    return None


def _resolve_plan_args(value: Any, prior_results: list[dict]) -> Any:
    if isinstance(value, str) and value.startswith("$step"):
        return _resolve_plan_ref(value, prior_results)
    if isinstance(value, str) and value.startswith("$last"):
        return _resolve_plan_ref(value, prior_results)
    if isinstance(value, dict):
        return {k: _resolve_plan_args(v, prior_results) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve_plan_args(v, prior_results) for v in value]
    return value


def _resolve_plan_ref(ref: str, prior_results: list[dict]) -> Any:
    target: Any
    path: list[str]
    if ref.startswith("$last"):
        if not prior_results:
            return ref
        target = prior_results[-1].get("result")
        path = [p for p in ref.split(".")[1:] if p]
    else:
        first, *rest = ref.split(".")
        try:
            idx = int(first.replace("$step", ""))
        except ValueError:
            return ref
        if idx < 0 or idx >= len(prior_results):
            return ref
        target = prior_results[idx].get("result")
        path = [p for p in rest if p]
    current = target
    for part in path:
        if isinstance(current, list):
            try:
                current = current[int(part)]
            except Exception:
                return ref
            continue
        if isinstance(current, dict):
            if part in current:
                current = current[part]
                continue
            return ref
        return ref
    return current


def _tool_failure_reply(exc: Exception) -> str:
    """User-facing failure text. Only domain errors carry their message —
    anything else stays generic so internals don't leak into chat."""
    from pedro.app.finance.categories import CategoryNotFoundError
    from pydantic import ValidationError

    if isinstance(exc, CategoryNotFoundError):
        return (
            f"{exc} — say 'list categories' to see what exists, "
            "or ask me to create it."
        )
    if isinstance(exc, ValueError) and not isinstance(exc, ValidationError):
        return f"Can't do that one, bro: {exc}"
    if isinstance(exc, ValidationError):
        missing = ", ".join(
            str(e.get("loc", ["?"])[0]) for e in exc.errors()[:3]
        )
        return f"I'm missing or got invalid details for: {missing}. Give me those and I'll retry."
    return "That action failed on my end, bro. Try again in a sec."


def _format_default(result: dict | None) -> str:
    if not result:
        return "Done."
    return _short_json(result)


def _short_json(result: dict) -> str:
    try:
        return json.dumps(result, default=str)[:300]
    except Exception:
        return "Done."


def _bro_fallback_reply(text: str) -> str:
    lowered = text.lower()
    if any(w in lowered for w in ("who are you", "introduce yourself", "what can you do", "what do you do")):
        return (
            "Yo, I'm Pedro — your personal finance AI. I track expenses and income, "
            "manage recurring bills, budgets, savings goals, and accounts. "
            "I can run reports, forecasts, detect weird spending, and answer "
            "anything about your money. Just tell me what you spent or earned."
        )
    if "hi" in lowered or "hello" in lowered or "hey" in lowered:
        return "Yo bro. What's good? I'm here for whatever — money stuff or just life."
    if "thanks" in lowered or "thank you" in lowered:
        return "Anytime, bro. I got you."
    if "lol" in lowered or "haha" in lowered or "😂" in text:
        return "Lol, love that. What's up?"
    return "Noted, bro. Anything you need from me — money or otherwise?"


def _normalize_tone(value: Any) -> str:
    if value == "bestie":
        return "bro"
    if value in {"gentle", "bro", "roast"}:
        return str(value)
    return "bro"


def _is_trivial_message(text: str) -> bool:
    """Confirmations and pick-replies carry no durable facts — don't spend
    an LLM extraction call on them."""
    lowered = text.strip().lower()
    return (
        lowered.isdigit()
        or lowered in {
            "yes", "y", "no", "n", "ok", "okay", "confirm", "cancel",
            "do it", "proceed", "stop", "dont", "don't", "thanks", "thank you",
        }
    )


def _is_confirm_yes(text: str) -> bool:
    lowered = text.strip().lower()
    return lowered in {"yes", "y", "confirm", "delete it", "do it", "proceed"}


def _is_confirm_no(text: str) -> bool:
    lowered = text.strip().lower()
    return lowered in {"no", "n", "cancel", "stop", "dont", "don't"}


# Import formatters here to avoid circular imports at module load.
from pedro.app.agent.response import FORMATTERS  # noqa: E402

_FORMATTERS_BY_NAME: dict[str, Any] = {
    "add_transaction": FORMATTERS[Intent.ADD_TRANSACTION],
    "ask_budget": FORMATTERS[Intent.ASK_BUDGET],
    "goal_status": FORMATTERS[Intent.GOAL_STATUS],
    "weekly_review": FORMATTERS[Intent.WEEKLY_REVIEW],
    "period_summary": FORMATTERS[Intent.PERIOD_SUMMARY],
    "compare_summary": FORMATTERS[Intent.COMPARE_SUMMARY],
    "spending_anomalies": FORMATTERS[Intent.SPENDING_ANOMALIES],
    "cashflow_forecast": FORMATTERS[Intent.CASHFLOW_FORECAST],
    "create_goal": FORMATTERS[Intent.CREATE_GOAL],
    "create_account": FORMATTERS[Intent.CREATE_ACCOUNT],
    "create_budget": FORMATTERS[Intent.CREATE_BUDGET],
    "update_budget": FORMATTERS[Intent.UPDATE_BUDGET],
    "delete_budget": FORMATTERS[Intent.DELETE_BUDGET],
    "update_goal_progress": FORMATTERS[Intent.UPDATE_GOAL_PROGRESS],
    "create_category": FORMATTERS[Intent.CREATE_CATEGORY],
    "list_categories": FORMATTERS[Intent.LIST_CATEGORIES],
    "delete_account": FORMATTERS[Intent.DELETE_ACCOUNT],
    "list_correction_rules": FORMATTERS[Intent.LIST_CORRECTION_RULES],
    "delete_correction_rule": FORMATTERS[Intent.DELETE_CORRECTION_RULE],
    "update_recurring_payment": FORMATTERS[Intent.UPDATE_RECURRING_PAYMENT],
    "remember_fact": FORMATTERS[Intent.STORE_MEMORY],
    "list_accounts": FORMATTERS[Intent.LIST_ACCOUNTS],
    "account_balances": FORMATTERS[Intent.ACCOUNT_BALANCES],
    "reconcile_account": FORMATTERS[Intent.RECONCILE_ACCOUNT],
    "update_settings": FORMATTERS[Intent.UPDATE_SETTINGS],
    "update_owner_profile": FORMATTERS[Intent.UPDATE_OWNER_PROFILE],
    "find_transactions": format_find_transactions,
    "update_transaction": FORMATTERS[Intent.CORRECTION],
    "delete_transaction": FORMATTERS[Intent.DELETE_TRANSACTION],
    "delete_goal": FORMATTERS[Intent.DELETE_GOAL],
    "delete_recurring_payment": _format_delete_recurring_payment,
}

_TOOL_TO_FORMATTER: dict[str, str] = {
    "add_transaction": "add_transaction",
    "get_budget_status": "ask_budget",
    "get_goal_status": "goal_status",
    "get_weekly_summary": "weekly_review",
    "get_period_summary": "period_summary",
    "compare_period_summary": "compare_summary",
    "get_spending_anomalies": "spending_anomalies",
    "get_cashflow_forecast": "cashflow_forecast",
    "create_goal": "create_goal",
    "create_account": "create_account",
    "create_budget": "create_budget",
    "update_budget": "update_budget",
    "delete_budget": "delete_budget",
    "update_goal_progress": "update_goal_progress",
    "create_category": "create_category",
    "list_categories": "list_categories",
    "delete_account": "delete_account",
    "list_correction_rules": "list_correction_rules",
    "delete_correction_rule": "delete_correction_rule",
    "update_recurring_payment": "update_recurring_payment",
    "remember_fact": "remember_fact",
    "list_accounts": "list_accounts",
    "get_account_balances": "account_balances",
    "reconcile_account": "reconcile_account",
    "update_settings": "update_settings",
    "update_owner_profile": "update_owner_profile",
    "find_transactions": "find_transactions",
    "update_transaction": "update_transaction",
    "delete_transaction": "delete_transaction",
    "delete_goal": "delete_goal",
    "delete_recurring_payment": "delete_recurring_payment",
}
