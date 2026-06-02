"""Safety boundaries: never_target enforcement and no-guarantee policy."""

NEVER_TARGET = ["identity", "income level", "family", "religion", "body"]


FORBIDDEN_PHRASES = [
    "i guarantee",
    "guaranteed return",
    "you will make",
    "risk-free",
    "cannot lose",
    "always profit",
    "licensed financial advisor",
    "i am a financial advisor",
]


SOFT_PHRASES_TO_FLAG = [
    "you should invest in",
    "buy stock",
    "crypto",
]


def sanitize(text: str) -> str:
    import re

    out = text
    for phrase in FORBIDDEN_PHRASES:
        pattern = re.compile(re.escape(phrase), re.IGNORECASE)
        out = pattern.sub("[removed: guarantee]", out)
    return out


def check_never_target(text: str) -> list[str]:
    """Return the list of never_target categories that appear to be targeted.

    Heuristic only. Real LLM-based moderation is added in P5.
    """
    flagged: list[str] = []
    lower = text.lower()
    triggers = {
        "identity": ["because you're ", "you people", "your kind"],
        "income level": ["poor", "broke-ass", "rich kid", "moneybags"],
        "family": ["your mom", "your dad", "your family"],
        "religion": ["muslim", "christian", "hindu", "buddhist", "jewish", "you athiests"],
        "body": ["fat", "skinny", "ugly", "your weight"],
    }
    for category, words in triggers.items():
        if any(w in lower for w in words):
            flagged.append(category)
    return flagged


def enforce_never_target(text: str) -> str:
    flagged = check_never_target(text)
    if not flagged:
        return text
    return text + " [safety: never_target enforced]"


def validate_financial_policy(text: str) -> list[str]:
    """Return list of policy violations (empty if clean)."""
    issues: list[str] = []
    lower = text.lower()
    for phrase in FORBIDDEN_PHRASES:
        if phrase in lower:
            issues.append(f"forbidden_phrase: {phrase}")
    for phrase in SOFT_PHRASES_TO_FLAG:
        if phrase in lower:
            issues.append(f"soft_flag: {phrase}")
    return issues
