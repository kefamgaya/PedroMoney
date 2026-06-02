"""Tone and roast level application."""


TONE_OPENERS = {
    "gentle": [
        "Quick note: ",
        "Just so you know, ",
        "Heads up: ",
    ],
    "bestie": [
        "Bro, ",
        "Real talk: ",
        "Lowkey, ",
        "Listen, ",
        "Okay, ",
    ],
    "roast": [
        "Discipline arc time. ",
        "Your wallet called. ",
        "We need to talk. ",
        "Bro. ",
    ],
}


ROAST_LINES = {
    1: ["Just a tiny note.", "Heads up.", "Worth a look."],
    2: ["Real talk though.", "Lowkey though.", "Just saying."],
    3: ["Bro.", "Listen.", "Okay, real talk."],
    4: ["Bestie, come on now.", "Discipline arc, please.", "We can do better."],
    5: [
        "Your wallet is crying.",
        "The savings account needs an exorcism.",
        "Discipline arc is on life support.",
    ],
}


def opener_for(tone: str) -> str:
    import random

    choices = TONE_OPENERS.get(tone, TONE_OPENERS["bestie"])
    return random.choice(choices)


def roast_line_for(level: int) -> str:
    import random

    level = max(1, min(level, 5))
    return random.choice(ROAST_LINES[level])


def style(text: str, *, tone: str, roast_level: int, prepend_opener: bool = True) -> str:
    """Apply tone and roast level to a base response.

    For deterministic tests, set `prepend_opener=False` and the caller
    can pass a fixed string.
    """
    if not prepend_opener:
        return text
    if roast_level >= 4 and tone in ("bestie", "roast"):
        return f"{roast_line_for(roast_level)} {text}"
    return f"{opener_for(tone)}{text}"


def should_roast(*, roast_enabled: bool, roast_level: int, topic: str) -> bool:
    """Decide whether a roast is appropriate for the given topic."""
    if not roast_enabled or roast_level < 1:
        return False
    spending_topics = {"overspending", "budget_warning", "hard_limit", "anomaly"}
    return topic in spending_topics
