"""Deterministic response formatting for tool results.

Each intent has a templated formatter. The orchestrator picks the right
formatter and pipes the result through safety + personality.
"""

from pedro.app.agent.intents import Intent


def format_add_transaction(result: dict) -> str:
    amount = int(result.get("amount", 0))
    currency = result.get("currency", "TZS")
    category = result.get("categoryId", "unknown")
    confidence = float(result.get("confidence", 1.0))
    conf_note = "" if confidence >= 0.8 else f" (confidence {int(confidence * 100)}%)"
    return f"Logged: {amount:,} {currency} on {category}{conf_note}."


def format_budget_status(result: dict) -> str:
    statuses = result.get("statuses", [])
    if not statuses:
        return "No active budgets yet."
    lines: list[str] = []
    for s in statuses:
        name = s["budget"].get("name", "Budget")
        spent = s["spent"]
        amount = int(s["budget"].get("amount", 0))
        pct = int(s["percent"] * 100)
        warn = ""
        if s["hard_limit"]:
            warn = " — over the hard limit, watch it"
        elif s["warning"]:
            warn = " — heads up, you're close to the limit"
        lines.append(f"{name}: {spent:,}/{amount:,} ({pct}%){warn}.")
    return "\n".join(lines)


def format_goal_status(result: dict) -> str:
    statuses = result.get("statuses", [])
    if not statuses:
        return "No active goals yet."
    lines: list[str] = []
    for s in statuses:
        name = s["goal"].get("name", "Goal")
        current = s["current"]
        target = s["target"]
        pct = int(s["percent"] * 100)
        days = s.get("days_left")
        pace = s.get("required_daily")
        if s["completed"]:
            lines.append(f"{name}: done. {current:,}/{target:,} (100%).")
        elif pace is not None and days is not None:
            lines.append(
                f"{name}: {current:,}/{target:,} ({pct}%). Need {pace:,}/day for {days} days."
            )
        else:
            lines.append(f"{name}: {current:,}/{target:,} ({pct}%).")
    return "\n".join(lines)


def format_weekly_summary(result: dict) -> str:
    spent = int(result.get("total_spent", 0))
    income = int(result.get("total_income", 0))
    net = int(result.get("net", income - spent))
    top = result.get("top_categories", [])
    top_str = ", ".join(f"{c['category']} {c['amount']:,}" for c in top[:3]) or "no expenses yet"
    return (
        f"Week of {result.get('week_start')}: spent {spent:,}, income {income:,}, net {net:,}.\n"
        f"Top categories: {top_str}."
    )


def format_create_goal(result: dict) -> str:
    name = result.get("name", "Goal")
    target = int(result.get("targetAmount", 0))
    currency = result.get("currency", "TZS")
    return f"Created goal: {name} target {target:,} {currency}."


def format_update_settings(result: dict) -> str:
    return f"Settings updated: tone={result.get('tone', 'bestie')}, roastLevel={result.get('roastLevel', 3)}."


FORMATTERS = {
    Intent.ADD_TRANSACTION: format_add_transaction,
    Intent.ASK_BUDGET: format_budget_status,
    Intent.GOAL_STATUS: format_goal_status,
    Intent.WEEKLY_REVIEW: format_weekly_summary,
    Intent.CREATE_GOAL: format_create_goal,
    Intent.UPDATE_SETTINGS: format_update_settings,
}


def format_response(intent: Intent, tool_result: dict | None) -> str:
    if tool_result is None:
        return "Okay, noted."
    formatter = FORMATTERS.get(intent)
    if formatter is None:
        return "Done."
    return formatter(tool_result)
