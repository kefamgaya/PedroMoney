from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pedro.app.agent.context import AgentContext, ContextLoader, EventLogger, Memory
from pedro.app.agent.extraction import (
    extract_goal,
    extract_settings,
    extract_transaction,
)
from pedro.app.agent.intent_classifier import IntentClassifier
from pedro.app.agent.intents import Intent
from pedro.app.agent.llm import LLMClient
from pedro.app.agent.personality import style
from pedro.app.agent.prompts import build_personality_system_prompt
from pedro.app.agent.response import format_response
from pedro.app.agent.safety import (
    enforce_never_target,
    sanitize,
    validate_financial_policy,
)
from pedro.app.agent.tools import ToolRegistry
from pedro.app.logging_config import get_logger

if TYPE_CHECKING:
    from pedro.app.agent.memory_extractor import MemoryExtractor

log = get_logger("pedro.agent")


@dataclass
class AgentResponse:
    text: str
    intent: Intent
    tool_calls: list[dict] = field(default_factory=list)
    tool_results: list[dict] = field(default_factory=list)
    source: str = "template"


class Orchestrator:
    def __init__(
        self,
        context_loader: ContextLoader,
        classifier: IntentClassifier,
        tools: ToolRegistry,
        memory: Memory,
        event_logger: EventLogger,
        transactions_service: Any | None = None,
        goals_service: Any | None = None,
        llm: LLMClient | None = None,
        memory_extractor: "MemoryExtractor | None" = None,
    ) -> None:
        self._context = context_loader
        self._classifier = classifier
        self._tools = tools
        self._memory = memory
        self._events = event_logger
        self._transactions = transactions_service
        self._goals = goals_service
        self._llm = llm
        self._extractor = memory_extractor
        self._pending_action: dict[str, Any] | None = None

    async def handle(self, text: str, *, update_id: str | None = None) -> AgentResponse:
        normalized = text.strip()
        if not normalized:
            return AgentResponse(text="", intent=Intent.UNKNOWN)

        pending = await self._consume_pending_action(normalized)
        if pending is not None:
            return pending

        context = await self._context.load()
        intent = await self._classifier.classify(normalized)

        tool_calls: list[dict] = []
        tool_results: list[dict] = []
        tool_result_payload: dict | None = None

        if intent == Intent.ADD_TRANSACTION:
            extraction = extract_transaction(
                normalized,
                default_currency=context.settings.get("defaultCurrency", "TZS"),
            )
            if extraction.amount <= 0 or extraction.confidence < 0.5:
                return AgentResponse(
                    text=_clarify_transaction(extraction),
                    intent=intent,
                    source="template",
                )
            payload = {
                "type": extraction.type,
                "amount": extraction.amount,
                "category": extraction.category,
                "currency": extraction.currency,
                "date": extraction.date.isoformat(),
                "merchant": extraction.merchant,
                "notes": extraction.notes,
                "confidence": extraction.confidence,
                "raw_text": normalized,
                "idempotency_key": f"tg-{hash(normalized)}",
            }
            tool_calls.append({"name": "add_transaction", "args": payload})
            try:
                result = await self._tools.call("add_transaction", payload)
            except Exception as exc:
                log.error("add_transaction_failed", error=str(exc))
                return AgentResponse(
                    text=f"Could not log that: {exc}",
                    intent=intent,
                    tool_calls=tool_calls,
                )
            tool_results.append({"name": "add_transaction", "result": result})
            tool_result_payload = result

        elif intent == Intent.ASK_BUDGET:
            category = _extract_category_mention(normalized)
            payload = {"category": category}
            tool_calls.append({"name": "get_budget_status", "args": payload})
            result = await self._tools.call("get_budget_status", payload)
            tool_results.append({"name": "get_budget_status", "result": result})
            tool_result_payload = result

        elif intent == Intent.GOAL_STATUS:
            name = _extract_goal_name_mention(normalized)
            payload = {"name": name}
            tool_calls.append({"name": "get_goal_status", "args": payload})
            result = await self._tools.call("get_goal_status", payload)
            tool_results.append({"name": "get_goal_status", "result": result})
            tool_result_payload = result

        elif intent == Intent.WEEKLY_REVIEW:
            payload: dict[str, Any] = {}
            tool_calls.append({"name": "get_weekly_summary", "args": payload})
            result = await self._tools.call("get_weekly_summary", payload)
            tool_results.append({"name": "get_weekly_summary", "result": result})
            tool_result_payload = result

        elif intent == Intent.PERIOD_SUMMARY:
            payload = {"period": _extract_period_token(normalized)}
            tool_calls.append({"name": "get_period_summary", "args": payload})
            result = await self._tools.call("get_period_summary", payload)
            tool_results.append({"name": "get_period_summary", "result": result})
            tool_result_payload = result

        elif intent == Intent.CREATE_GOAL:
            extraction = extract_goal(
                normalized,
                default_currency=context.settings.get("defaultCurrency", "TZS"),
            )
            payload = {
                "name": extraction["name"],
                "target_amount": extraction["target_amount"],
                "currency": extraction["currency"],
                "deadline": extraction["deadline"],
                "priority": extraction["priority"],
            }
            tool_calls.append({"name": "create_goal", "args": payload})
            try:
                result = await self._tools.call("create_goal", payload)
            except Exception as exc:
                log.error("create_goal_failed", error=str(exc))
                return AgentResponse(
                    text=f"Could not create goal: {exc}",
                    intent=intent,
                    tool_calls=tool_calls,
                )
            tool_results.append({"name": "create_goal", "result": result})
            tool_result_payload = result

        elif intent == Intent.UPDATE_SETTINGS:
            payload = extract_settings(normalized)
            tool_calls.append({"name": "update_settings", "args": payload})
            result = await self._tools.call("update_settings", payload)
            tool_results.append({"name": "update_settings", "result": result})
            tool_result_payload = result

        elif intent == Intent.DELETE_TRANSACTION:
            prompt = await self._prepare_transaction_delete(normalized)
            return AgentResponse(text=prompt, intent=intent, source="template")

        elif intent == Intent.DELETE_GOAL:
            prompt = await self._prepare_goal_delete(normalized)
            return AgentResponse(text=prompt, intent=intent, source="template")

        elif intent == Intent.CORRECTION:
            result = {"statuses": []}
            tool_result_payload = result

        elif intent == Intent.BESTIE_CHAT:
            tool_result_payload = None

        base = format_response(intent, tool_result_payload)
        if intent in (Intent.BESTIE_CHAT, Intent.UNKNOWN):
            base = _bro_reply(normalized)

        source = "template"
        llm_reply = await self._generate_reply_with_llm(
            text=normalized,
            intent=intent,
            tool_result=tool_result_payload,
            context=context,
        )
        if llm_reply:
            base = llm_reply
            source = "llm"

        if source == "template":
            tone = _normalize_tone(context.settings.get("tone"))
            roast_level = int(context.settings.get("roastLevel", 3))
            roast_enabled = bool(context.settings.get("roastEnabled", True))
            topic = _topic_for_intent(intent, tool_result_payload)
            from pedro.app.agent.personality import should_roast

            if should_roast(roast_enabled=roast_enabled, roast_level=roast_level, topic=topic):
                base = style(base, tone="roast", roast_level=roast_level)
            else:
                base = style(base, tone=tone, roast_level=roast_level)

        base = sanitize(base)
        base = enforce_never_target(base)
        issues = validate_financial_policy(base)
        if issues:
            log.warning("policy_issues", issues=issues)
            base = "[policy check: response softened] " + base

        try:
            await self._events.log(
                intent=intent.value,
                user_message=normalized,
                assistant_message=base,
                tool_calls=tool_calls,
                update_id=update_id,
            )
        except Exception as exc:
            log.warning("event_log_failed", error=str(exc))

        if self._memory is not None:
            try:
                await self._memory.add_turn(
                    normalized,
                    role="user",
                    intent=intent.value,
                    source_event_id=update_id,
                )
                await self._memory.add_turn(
                    base,
                    role="assistant",
                    intent=intent.value,
                    source_event_id=update_id,
                )
            except Exception as exc:
                log.warning("memory_turn_store_failed", error=str(exc))

        if self._extractor is not None:
            try:
                await self._extractor.extract_and_store(
                    normalized, intent=intent.value, source_event_id=update_id
                )
            except Exception as exc:
                log.warning("memory_extract_failed", error=str(exc))

        return AgentResponse(
            text=base,
            intent=intent,
            tool_calls=tool_calls,
            tool_results=tool_results,
            source=source,
        )

    async def _generate_reply_with_llm(
        self,
        *,
        text: str,
        intent: Intent,
        tool_result: dict | None,
        context: AgentContext,
    ) -> str | None:
        if self._llm is None:
            return None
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
            user_content = f'User said: "{text}"\nIntent: {intent.value}'
            recent_turns: list[dict] = []
            try:
                recent_turns = await self._memory.recent_turns(limit=10)
            except Exception as exc:
                log.warning("memory_recent_turns_failed", error=str(exc))
            if recent_turns:
                rendered = []
                for t in recent_turns[-10:]:
                    role = (t.get("role") or "user").upper()
                    rendered.append(f"{role}: {t.get('content','')}")
                user_content += "\n\nRecent conversation (oldest first):\n" + "\n".join(rendered)
            if tool_result is not None:
                import json

                user_content += "\n\nFinance data (use these numbers exactly):\n" + json.dumps(
                    tool_result, indent=2, default=str
                )
            if context.active_budgets:
                bullets = "\n".join(
                    f"- {s['budget'].get('name')}: spent {s['spent']:,} of {int(s['budget']['amount']):,}"
                    for s in context.active_budgets
                )
                user_content += "\n\nActive budgets:\n" + bullets
            if context.active_goals:
                bullets = "\n".join(
                    f"- {s['goal'].get('name')}: {s['current']:,} of {s['target']:,}"
                    + (
                        f" (need {s['required_daily']:,}/day for {s['days_left']} days)"
                        if s.get("required_daily")
                        else ""
                    )
                    for s in context.active_goals
                )
                user_content += "\n\nActive goals:\n" + bullets
            try:
                mems = await self._memory.recall(text, top_k=5)
            except Exception as exc:
                log.warning("memory_retrieve_failed", error=str(exc))
                mems = []
            if mems:
                bullets = "\n".join(
                    f"- [{m.get('kind','fact')}] {m.get('content','')}" for m in mems
                )
                user_content += "\n\nRelevant long-term memories:\n" + bullets
            messages = [
                {"role": "system", "content": system},
                {"role": "user", "content": user_content},
            ]
            reply = await self._llm.chat(messages, temperature=0.7, max_tokens=300)
            return reply.strip() if reply else None
        except Exception as exc:
            log.warning("llm_reply_failed", error=str(exc))
            return None

    async def _consume_pending_action(self, text: str) -> AgentResponse | None:
        if self._pending_action is None:
            return None
        if _is_confirm_no(text):
            self._pending_action = None
            return AgentResponse(
                text="Cool, I canceled that delete, bro.",
                intent=Intent.UNKNOWN,
                source="template",
            )
        if not _is_confirm_yes(text):
            return None
        pending = self._pending_action
        self._pending_action = None
        try:
            result = await self._tools.call(pending["tool_name"], pending["payload"])
        except Exception as exc:
            log.error("pending_action_failed", tool_name=pending["tool_name"], error=str(exc))
            return AgentResponse(
                text=f"I couldn't finish that delete: {exc}",
                intent=pending["intent"],
                source="template",
            )
        return AgentResponse(
            text=format_response(pending["intent"], result),
            intent=pending["intent"],
            tool_calls=[{"name": pending["tool_name"], "args": pending["payload"]}],
            tool_results=[{"name": pending["tool_name"], "result": result}],
            source="template",
        )

    async def _prepare_transaction_delete(self, text: str) -> str:
        if self._transactions is None:
            return "Delete isn't wired yet on my side, bro."
        tx_type = None
        lowered = text.lower()
        if "income" in lowered or "salary" in lowered:
            tx_type = "income"
        elif any(token in lowered for token in ("expense", "spent", "paid", "bought")):
            tx_type = "expense"
        amount = _extract_amount_hint(text)
        category = _extract_category_mention(text)
        recent = await self._transactions.list_recent(limit=20, tx_type=tx_type)
        candidate = None
        for tx in recent:
            if amount is not None and int(tx.get("amount", 0)) != amount:
                continue
            if category is not None and tx.get("categoryId") != category:
                continue
            candidate = tx
            break
        if candidate is None and recent:
            if amount is None and category is None and ("last" in lowered or tx_type is not None):
                candidate = recent[0]
        if candidate is None:
            return "I couldn't find a matching transaction to delete, bro. Try 'delete my last transaction' or include the amount."
        self._pending_action = {
            "tool_name": "delete_transaction",
            "payload": {"document_id": candidate["$id"]},
            "intent": Intent.DELETE_TRANSACTION,
        }
        return (
            f"Delete this transaction: {int(candidate.get('amount', 0)):,} {candidate.get('currency', 'TZS')} "
            f"on {candidate.get('categoryId', 'unknown')}? Reply 'yes' to confirm or 'no' to cancel."
        )

    async def _prepare_goal_delete(self, text: str) -> str:
        if self._goals is None:
            return "Goal delete isn't wired yet on my side, bro."
        name = _extract_goal_delete_name(text)
        if not name:
            return "Tell me which goal to delete, bro. Example: delete goal Macbook."
        candidate = await self._goals.find_active_by_name(name)
        if candidate is None:
            return f"I couldn't find an active goal matching '{name}', bro."
        self._pending_action = {
            "tool_name": "delete_goal",
            "payload": {"goal_id": candidate["$id"]},
            "intent": Intent.DELETE_GOAL,
        }
        return f"Delete goal '{candidate.get('name', 'goal')}'? Reply 'yes' to confirm or 'no' to cancel."


def _extract_category_mention(text: str) -> str | None:
    lowered = text.lower()
    for slug in (
        "food",
        "transport",
        "rent",
        "entertainment",
        "shopping",
        "utilities",
        "health",
        "savings",
    ):
        if slug in lowered:
            return slug
    return None


def _extract_goal_name_mention(text: str) -> str | None:
    import re

    match = re.search(r"(macbook|trip|emergency|car|house|laptop|phone)", text.lower())
    if match:
        return match.group(1)
    return None


def _topic_for_intent(intent: Intent, tool_result: dict | None) -> str:
    if intent == Intent.ASK_BUDGET and tool_result:
        for s in tool_result.get("statuses", []):
            if s.get("hard_limit"):
                return "hard_limit"
            if s.get("warning"):
                return "budget_warning"
    return "default"


def _bro_reply(text: str) -> str:
    lowered = text.lower()
    if "hi" in lowered or "hello" in lowered or "hey" in lowered:
        return "Yo bro. What did you spend today, or do you want a budget check?"
    if "thanks" in lowered or "thank you" in lowered:
        return "Anytime, bro. Drop the next expense when it hits so I can track it."
    if "lol" in lowered or "haha" in lowered or "😂" in text:
        return "Lol. Money is still watching though. What did that laugh cost us today?"
    return "Noted. Tell me what you spent, what came in, or if you want a budget check."


def _clarify_transaction(extraction) -> str:
    if extraction.type == "income":
        return "I can log that income, bro, but I still need the amount. Tell me how much came in."
    category_hint = ""
    if extraction.category not in {"other_expense", "other_income"}:
        category_hint = f" on {extraction.category}"
    return (
        "I can log that expense"
        f"{category_hint}, but I still need the amount. Tell me how much you spent."
    )


def _normalize_tone(value: Any) -> str:
    if value == "bestie":
        return "bro"
    if value in {"gentle", "bro", "roast"}:
        return str(value)
    return "bro"


def _extract_period_token(text: str) -> str:
    lowered = text.lower()
    if any(token in lowered for token in ("today", "daily", "day")):
        return "day"
    if any(token in lowered for token in ("month", "monthly")):
        return "month"
    return "week"


def _is_confirm_yes(text: str) -> bool:
    lowered = text.strip().lower()
    return lowered in {"yes", "y", "confirm", "delete it", "do it", "proceed"}


def _is_confirm_no(text: str) -> bool:
    lowered = text.strip().lower()
    return lowered in {"no", "n", "cancel", "stop", "dont", "don't"}


def _extract_amount_hint(text: str) -> int | None:
    import re

    match = re.search(r"(\d+(?:\.\d+)?)\s*([kKmM]?)\b", text)
    if not match:
        return None
    value = float(match.group(1))
    suffix = match.group(2).lower()
    if suffix == "k":
        return int(value * 1_000)
    if suffix == "m":
        return int(value * 1_000_000)
    return int(value)


def _extract_goal_delete_name(text: str) -> str | None:
    import re

    match = re.search(r"(?:delete|remove)\s+(?:my\s+)?goal\s+(.+)$", text, flags=re.I)
    if match:
        return match.group(1).strip(" .!?")
    return _extract_goal_name_mention(text)
