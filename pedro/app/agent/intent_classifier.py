import re
from typing import Awaitable, Callable

from pedro.app.agent.intents import COMMAND_TO_INTENT, Intent


TRANSACTION_TRIGGERS = [
    r"\bspent\b",
    r"\bpaid\b",
    r"\bpay\b",
    r"\bbought\b",
    r"\bpurchased\b",
    r"\bgot paid\b",
    r"\breceived\b",
    r"\bearn(?:ed)?\b",
    r"\bsend\b",
    r"\btransferred?\b",
]

INCOME_HINTS = [r"\bgot paid\b", r"\breceived\b", r"\bearn(?:ed)?\b", r"\bsalary\b", r"\bgift\b"]
EXPENSE_HINTS = [r"\bspent\b", r"\bpaid\b", r"\bpay\b", r"\bbought\b", r"\bpurchased\b"]

BUDGET_HINTS = [r"\bbudget\b", r"\bspent on .* so far\b", r"\bremaining\b", r"\bcan i (?:afford|spend)\b"]
GOAL_HINTS = [r"\bgoal\b", r"\bsave\b", r"\bsaving\b", r"\bhow (?:is|are) .* going\b", r"\bmacbook\b"]
SETTINGS_HINTS = [
    r"\broast\b",
    r"\bquiet hours\b",
    r"\bcheck.?in\b",
    r"\btone\b",
    r"\bpause\b",
    r"\bresume\b",
]
WEEKLY_HINTS = [r"\bweekly\b", r"\breview\b", r"\bhow (?:did|am i doing)\b", r"\bsummary\b"]
SUMMARY_HINTS = [
    r"\btoday\b",
    r"\bdaily\b",
    r"\bthis day\b",
    r"\bthis month\b",
    r"\bmonthly\b",
    r"\bthis week\b",
    r"\btransactions? summary\b",
    r"\bspend(?:ing)? summary\b",
]
DELETE_HINTS = [r"\bdelete\b", r"\bremove\b", r"\berase\b"]
CORRECTION_HINTS = [r"\bactually\b", r"\bcorrection\b", r"\bchange\b", r"\bfix\b", r"\bit was\b"]


class IntentClassifier:
    """Hybrid rule + LLM classifier. Defaults to rules; LLM is optional."""

    def __init__(self, llm_classify: Callable[[str, list[str]], Awaitable[str]] | None = None) -> None:
        self._llm = llm_classify

    async def classify(self, text: str) -> Intent:
        if not text:
            return Intent.UNKNOWN
        stripped = text.strip()
        if stripped in COMMAND_TO_INTENT:
            return COMMAND_TO_INTENT[stripped]
        for cmd, intent in COMMAND_TO_INTENT.items():
            if stripped.startswith(cmd + " "):
                return intent
        rule_intent = _rule_classify(stripped)
        if rule_intent is not None:
            return rule_intent
        if self._llm is not None:
            try:
                raw = await self._llm(stripped, [i.value for i in Intent])
                return Intent(raw)
            except (ValueError, KeyError):
                pass
        return Intent.BESTIE_CHAT


def _rule_classify(text: str) -> Intent | None:
    lower = text.lower()

    if _any(lower, INCOME_HINTS) or _any(lower, EXPENSE_HINTS) or _any(lower, TRANSACTION_TRIGGERS):
        return Intent.ADD_TRANSACTION

    if _any(lower, CORRECTION_HINTS) and _extract_amount(text) is not None:
        return Intent.CORRECTION

    if _any(lower, DELETE_HINTS):
        if "goal" in lower:
            return Intent.DELETE_GOAL
        if any(token in lower for token in ("transaction", "expense", "income", "spent", "paid", "bought", "last")):
            return Intent.DELETE_TRANSACTION

    if _any(lower, SUMMARY_HINTS) and any(
        token in lower for token in ("spent", "spending", "transactions", "income", "expenses", "month", "today", "day")
    ):
        return Intent.PERIOD_SUMMARY

    if _any(lower, WEEKLY_HINTS):
        return Intent.WEEKLY_REVIEW

    if _any(lower, SETTINGS_HINTS):
        return Intent.UPDATE_SETTINGS

    if _any(lower, GOAL_HINTS):
        if _extract_amount(text) is not None and ("save" in lower or "goal" in lower):
            return Intent.CREATE_GOAL
        return Intent.GOAL_STATUS

    if _any(lower, BUDGET_HINTS):
        return Intent.ASK_BUDGET

    return None


def _any(text: str, patterns: list[str]) -> bool:
    return any(re.search(p, text) for p in patterns)


def _extract_amount(text: str) -> int | None:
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
