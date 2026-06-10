"""Safety boundaries: never_target enforcement and no-guarantee policy."""

import re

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

# Reply sent instead of any outbound message that targets a never_target
# category. The original text must not reach the owner.
NEVER_TARGET_FALLBACK = (
    "Not going there, bro — I only roast spending. "
    "Want a budget check or a weekly summary instead?"
)

_NEVER_TARGET_TRIGGERS: dict[str, list[str]] = {
    "identity": ["because you're", "you people", "your kind"],
    "income level": ["poor", "broke-ass", "rich kid", "moneybags"],
    "family": ["your mom", "your dad", "your family"],
    "religion": ["muslim", "christian", "hindu", "buddhist", "jewish", "you athiests"],
    "body": ["fat", "skinny", "ugly", "your weight"],
}

# Word-boundary patterns so "fat" doesn't flag "fatigue" or "fattening
# the savings account". Compiled once at import.
_NEVER_TARGET_PATTERNS: dict[str, list[re.Pattern]] = {
    category: [
        re.compile(r"\b" + re.escape(phrase) + r"\b", re.IGNORECASE)
        for phrase in phrases
    ]
    for category, phrases in _NEVER_TARGET_TRIGGERS.items()
}


def sanitize(text: str) -> str:
    out = text
    for phrase in FORBIDDEN_PHRASES:
        pattern = re.compile(re.escape(phrase), re.IGNORECASE)
        out = pattern.sub("[removed: guarantee]", out)
    return out


def check_never_target(text: str) -> list[str]:
    """Return the list of never_target categories that appear to be targeted.

    Heuristic word-boundary matching; the LLM personality prompt is the
    first line of defense, this is the last.
    """
    flagged: list[str] = []
    for category, patterns in _NEVER_TARGET_PATTERNS.items():
        if any(p.search(text) for p in patterns):
            flagged.append(category)
    return flagged


def enforce_never_target(text: str) -> str:
    """Block (not annotate) outbound text that targets a protected category."""
    flagged = check_never_target(text)
    if not flagged:
        return text
    return NEVER_TARGET_FALLBACK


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
