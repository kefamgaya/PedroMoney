"""Rule-based transaction extraction from free-form text.

Used as a deterministic fallback (and as a test double for the LLM-based
extraction prompt). The orchestrator can swap in an LLM extractor later
without changing the public interface.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

INCOME_TRIGGERS = ["got paid", "received", "earned", "salary", "gift", "refund", "bonus"]
EXPENSE_TRIGGERS = ["spent", "paid", "bought", "purchased", "cost", "pay for"]


@dataclass
class ExtractionResult:
    type: str
    amount: int
    category: str
    currency: str
    date: datetime
    merchant: str | None
    notes: str | None
    confidence: float


CATEGORY_KEYWORDS: dict[str, list[str]] = {
    "food": ["food", "pizza", "lunch", "dinner", "breakfast", "snack", "restaurant", "cafe", "kitchen", "eat"],
    "transport": ["transport", "uber", "bolt", "taxi", "bus", "fuel", "petrol", "dalla", "ride"],
    "rent": ["rent", "house", "apartment", "landlord"],
    "entertainment": ["movie", "cinema", "netflix", "spotify", "club", "concert", "game", "drinks"],
    "shopping": ["shopping", "clothes", "shoes", "bought", "amazon", "jumia"],
    "utilities": ["electricity", "water", "internet", "wifi", "luku", "bill", "utility", "utilities"],
    "health": ["pharmacy", "hospital", "doctor", "medicine", "gym"],
    "salary": ["salary", "paycheck", "wages", "pay slip"],
    "savings": ["savings", "save", "saved", "deposit"],
    "gift": ["gift", "received from"],
}


def extract_transaction(
    text: str,
    *,
    known_categories: list[str] | None = None,
    default_currency: str = "TZS",
    today: date | None = None,
) -> ExtractionResult:
    today = today or date.today()
    amount = _parse_amount(text)
    tx_type = _detect_type(text)
    category = _detect_category(text, known_categories or list(CATEGORY_KEYWORDS.keys()))
    parsed_date = _detect_date(text, today)
    merchant = _detect_merchant(text)
    confidence = _confidence(amount=amount, category=category, has_amount_token=amount is not None)
    return ExtractionResult(
        type=tx_type,
        amount=amount or 0,
        category=category,
        currency=default_currency,
        date=datetime.combine(parsed_date, datetime.min.time()),
        merchant=merchant,
        notes=None,
        confidence=confidence,
    )


def _parse_amount(text: str) -> int | None:
    matches = re.findall(r"(\d+(?:\.\d+)?)\s*([kKmMbB]?)\b", text)
    if not matches:
        return None
    # "bought 2 pizzas for 15k" — the suffixed number is the money; with
    # no suffix anywhere, the largest number beats counts like "3 beers".
    suffixed = [m for m in matches if m[1]]
    candidates = suffixed or matches
    return max(_amount_value(v, s) for v, s in candidates)


def _amount_value(raw: str, suffix: str) -> int:
    value = float(raw)
    suffix = suffix.lower()
    if suffix == "k":
        return int(value * 1_000)
    if suffix == "m":
        return int(value * 1_000_000)
    if suffix == "b":
        return int(value * 1_000_000_000)
    return int(value)


def _detect_type(text: str) -> str:
    lower = text.lower()
    for trigger in INCOME_TRIGGERS:
        if trigger in lower:
            return "income"
    for trigger in EXPENSE_TRIGGERS:
        if trigger in lower:
            return "expense"
    return "expense"


def _detect_category(text: str, known: list[str]) -> str:
    lower = text.lower()
    best: tuple[int, str] | None = None
    for slug in known:
        keywords = CATEGORY_KEYWORDS.get(slug, [slug])
        for kw in keywords:
            if kw in lower:
                score = len(kw)
                if best is None or score > best[0]:
                    best = (score, slug)
    if best is not None:
        return best[1]
    return "other_expense"


def _detect_date(text: str, today: date) -> date:
    lower = text.lower()
    if "yesterday" in lower:
        return today - timedelta(days=1)
    if "tomorrow" in lower:
        return today + timedelta(days=1)
    if "today" in lower:
        return today
    return today


def _detect_merchant(text: str) -> str | None:
    match = re.search(r"\b(?:at|from)\s+([A-Z][\w'&\-]+(?:\s+[A-Z][\w'&\-]+)?)", text)
    if match:
        return match.group(1)
    match = re.search(r"\b(?:at|from)\s+([a-z][\w'&\-]+(?:\s+[a-z][\w'&\-]+)?)", text)
    if match:
        return match.group(1)
    return None


def _confidence(*, amount: int | None, category: str, has_amount_token: bool) -> float:
    score = 0.5
    if amount is not None:
        score += 0.3
    if category not in ("other_expense", "other_income"):
        score += 0.15
    else:
        score -= 0.1
    if has_amount_token:
        score += 0.05
    return max(0.0, min(score, 1.0))


def extract_goal(
    text: str,
    *,
    default_currency: str = "TZS",
    today: date | None = None,
) -> dict:
    today = today or date.today()
    amount = _parse_amount(text)
    name = _detect_goal_name(text)
    deadline = _detect_goal_deadline(text, today)
    return {
        "name": name,
        "target_amount": amount or 0,
        "currency": default_currency,
        "deadline": deadline.isoformat() if deadline else None,
        "priority": "medium",
    }


def _detect_goal_name(text: str) -> str:
    cleaned = re.sub(r"^(i want to |i'm saving for |save for |goal[: ]+)\s*", "", text, flags=re.I)
    cleaned = re.sub(r"^/", "", cleaned)
    parts = re.split(r"\b(by|until|before|targe?t?|amount)\b", cleaned, maxsplit=1, flags=re.I)
    head = parts[0].strip().strip(".,!? ")
    if not head:
        return "Savings Goal"
    return head[:64]


def _detect_goal_deadline(text: str, today: date) -> date | None:
    lower = text.lower()
    if "by december" in lower:
        return date(today.year, 12, 31)
    if "by end of month" in lower:
        next_month = today.replace(day=28) + timedelta(days=4)
        last = next_month.replace(day=1) - timedelta(days=1)
        return last
    match = re.search(r"by\s+(\d{4})-(\d{1,2})-(\d{1,2})", text)
    if match:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    return None


def extract_settings(text: str) -> dict:
    lower = text.lower()
    out: dict = {}
    if "roast off" in lower or "stop roasting" in lower or "stop roast" in lower:
        out["roast_enabled"] = False
    if "roast on" in lower or "start roasting" in lower:
        out["roast_enabled"] = True
    level_match = re.search(r"roast.{0,8}?(\d)\b", lower)
    if level_match:
        out["roast_level"] = max(1, min(5, int(level_match.group(1))))
    if "tone" in lower:
        if "gentle" in lower:
            out["tone"] = "gentle"
        elif "roast" in lower:
            out["tone"] = "roast"
        elif "bro" in lower:
            out["tone"] = "bro"
        elif "bestie" in lower:
            out["tone"] = "bro"
    if "pause check" in lower or "no check" in lower:
        out["proactive_messages"] = False
    if "resume check" in lower or "start check" in lower:
        out["proactive_messages"] = True
    return out
