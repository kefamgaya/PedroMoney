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
        llm: LLMClient | None = None,
        memory_extractor: "MemoryExtractor | None" = None,
    ) -> None:
        self._context = context_loader
        self._classifier = classifier
        self._tools = tools
        self._memory = memory
        self._events = event_logger
        self._llm = llm
        self._extractor = memory_extractor

    async def handle(self, text: str, *, update_id: str | None = None) -> AgentResponse:
        normalized = text.strip()
        if not normalized:
            return AgentResponse(text="", intent=Intent.UNKNOWN)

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

        elif intent == Intent.CORRECTION:
            result = {"statuses": []}
            tool_result_payload = result

        elif intent == Intent.BESTIE_CHAT:
            tool_result_payload = None

        base = format_response(intent, tool_result_payload)
        if intent in (Intent.BESTIE_CHAT, Intent.UNKNOWN):
            base = _bestie_reply(normalized)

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
            tone = context.settings.get("tone", "bestie")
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

        if self._extractor is not None:
            try:
                await self._extractor.extract_and_store(normalized)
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
            tone = context.settings.get("tone", "bestie")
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
                mems = await self._memory.retrieve(text, limit=5)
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


def _bestie_reply(text: str) -> str:
    lowered = text.lower()
    if "hi" in lowered or "hello" in lowered or "hey" in lowered:
        return "Yo. What did money do today?"
    if "thanks" in lowered or "thank you" in lowered:
        return "Anytime, bestie."
    if "lol" in lowered or "haha" in lowered or "😂" in text:
        return "Lol. Money is still watching though."
    return "Noted. Tell me what you spent or what's on your mind."
