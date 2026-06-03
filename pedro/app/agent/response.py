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


def format_period_summary(result: dict) -> str:
    spent = int(result.get("total_spent", 0))
    income = int(result.get("total_income", 0))
    net = int(result.get("net", income - spent))
    balance = int(result.get("closing_balance", 0))
    count = int(result.get("transaction_count", 0))
    top = result.get("top_categories", [])
    top_str = ", ".join(f"{c['category']} {c['amount']:,}" for c in top[:3]) or "no expenses yet"
    lines = [
        (
            f"{result.get('period_label')}: {count} transactions, spent {spent:,}, "
            f"income {income:,}, net {net:,}, balance {balance:,}."
        )
    ]
    daily = result.get("daily_breakdown", [])
    if isinstance(daily, list) and len(daily) > 1:
        lines.extend(
            (
                f"{row.get('date')}: spent {int(row.get('total_spent', 0)):,}, "
                f"income {int(row.get('total_income', 0)):,}, net {int(row.get('net', 0)):,}."
            )
            for row in daily[:7]
        )
    lines.append(f"Top categories: {top_str}.")
    return "\n".join(lines)


def format_create_goal(result: dict) -> str:
    name = result.get("name", "Goal")
    target = int(result.get("targetAmount", 0))
    currency = result.get("currency", "TZS")
    return f"Created goal: {name} target {target:,} {currency}."


def format_update_settings(result: dict) -> str:
    tone = result.get("tone", "bro")
    if tone == "bestie":
        tone = "bro"
    return f"Settings updated: tone={tone}, roastLevel={result.get('roastLevel', 3)}."


def format_update_owner_profile(result: dict) -> str:
    name = result.get("displayName") or "bro"
    return f"Locked in. I'll call you {name}."


def format_find_transactions(result: dict) -> str:
    items = result.get("items", [])
    if not items:
        return "No matching transactions found."
    lines = [f"Found {len(items)} matching transactions:"]
    for idx, item in enumerate(items[:5], start=1):
        lines.append(
            (
                f"{idx}. {item.get('$id')}: {item.get('type', 'transaction')} "
                f"{int(item.get('amount', 0)):,} {item.get('currency', 'TZS')} "
                f"on {item.get('categoryId', 'unknown')} at {str(item.get('date', ''))[:10]}"
            )
        )
    return "\n".join(lines)


def format_update_transaction(result: dict) -> str:
    amount = int(result.get("amount", 0))
    currency = result.get("currency", "TZS")
    category = result.get("categoryId", "unknown")
    return f"Updated transaction: {amount:,} {currency} on {category}."


def format_compare_summary(result: dict) -> str:
    current = result.get("current", {})
    previous = result.get("previous", {})
    delta_net = int(result.get("delta_net", 0))
    return (
        f"{current.get('period_label')}: net {int(current.get('net', 0)):,}, spent {int(current.get('total_spent', 0)):,}.\n"
        f"Previous: net {int(previous.get('net', 0)):,}, spent {int(previous.get('total_spent', 0)):,}.\n"
        f"Change in net: {delta_net:,}."
    )


def format_account_balances(result: dict) -> str:
    rows = result.get("accounts", [])
    if not rows:
        return "No accounts yet."
    lines = [f"Total balance: {int(result.get('total_balance', 0)):,}."]
    for row in rows[:5]:
        account = row.get("account", {})
        lines.append(f"{account.get('name', 'Account')}: {int(row.get('balance', 0)):,} {account.get('currency', 'TZS')}.")
    return "\n".join(lines)


def format_create_budget(result: dict) -> str:
    if not result:
        return "Budget created."
    name = result.get("name", "Budget")
    amount = int(result.get("amount", 0))
    currency = result.get("currency", "TZS")
    category = result.get("categoryId", "other_expense")
    period = result.get("period", "monthly")
    return f"Budget created: {name} — {amount:,} {currency}/{period} on {category}."


def format_create_account(result: dict) -> str:
    return f"Created account: {result.get('name', 'Account')} ({result.get('type', 'cash')})."


def format_list_accounts(result: dict) -> str:
    items = result.get("items", [])
    if not items:
        return "No accounts yet."
    return "\n".join(
        f"{item.get('name', 'Account')}: {item.get('type', 'cash')} ({item.get('currency', 'TZS')})"
        for item in items[:10]
    )


def format_spending_anomalies(result: dict) -> str:
    items = result.get("items", [])
    if not items:
        return "No unusual spending jumps in that window."
    lines = ["Possible spending anomalies:"]
    for item in items[:5]:
        anomaly_type = item.get("type", "spike")
        if anomaly_type == "duplicate_charge":
            lines.append(
                f"{item.get('date')}: possible duplicate charge at {item.get('merchant', 'merchant')} for {int(item.get('amount', 0)):,} ({item.get('count', 2)} matches)."
            )
        else:
            lines.append(
                f"{item.get('date')}: {anomaly_type} on {item.get('category', 'unknown')} - {int(item.get('amount', 0)):,} vs baseline {int(item.get('baseline_amount', 0)):,}."
            )
    return "\n".join(lines)


def format_cashflow_forecast(result: dict) -> str:
    return (
        f"Next {int(result.get('forecast_days', 0))} days: start balance {int(result.get('start_balance', 0)):,}, "
        f"projected expenses {int(result.get('projected_expenses', 0)):,}, projected end balance {int(result.get('projected_end_balance', 0)):,}."
    )


def format_reconcile_account(result: dict) -> str:
    account = result.get("account", {})
    return (
        f"Reconciled {account.get('name', 'account')}: previous computed {int(result.get('previous_computed_balance', 0)):,}, "
        f"actual {int(result.get('actual_balance', 0)):,}, delta {int(result.get('delta', 0)):,}."
    )


def format_delete_transaction(result: dict) -> str:
    amount = int(result.get("amount", 0))
    currency = result.get("currency", "TZS")
    category = result.get("categoryId", "unknown")
    return f"Deleted transaction: {amount:,} {currency} on {category}."


def format_delete_goal(result: dict) -> str:
    if not result:
        return "Done."
    return f"Deleted goal: {result.get('name', '')}."


def format_update_goal_progress(result: dict) -> str:
    if not result:
        return "Goal progress updated."
    name = result.get("name", "Goal")
    current = int(result.get("currentAmount", 0))
    target = int(result.get("targetAmount", 0))
    return f"{name}: {current:,}/{target:,} saved."


def format_delete_budget(result: dict) -> str:
    if not result:
        return "Budget deleted."
    return f"Deleted budget: {result.get('name', '')}."


def format_update_budget(result: dict) -> str:
    if not result:
        return "Budget updated."
    name = result.get("name", "Budget")
    amount = int(result.get("amount", 0))
    currency = result.get("currency", "TZS")
    return f"Budget updated: {name} — {amount:,} {currency}."


def format_create_category(result: dict) -> str:
    if not result:
        return "Category created."
    return f"Category created: {result.get('slug', '')} ({result.get('label', '')})."


def format_list_categories(result: dict) -> str:
    items = result.get("categories", [])
    if not items:
        return "No categories found."
    lines = [f"{c.get('slug', '')} — {c.get('label', '')} ({c.get('kind', 'expense')})" for c in items]
    return "Categories:\n- " + "\n- ".join(lines)


def format_delete_account(result: dict) -> str:
    if not result:
        return "Account closed."
    return f"Account closed: {result.get('name', '')}."


def format_list_correction_rules(result: dict) -> str:
    items = result.get("rules", [])
    if not items:
        return "No correction rules yet."
    lines = [f"{r.get('merchant', '')} → {r.get('categoryId', '')} (hits: {r.get('hitCount', 0)})" for r in items]
    return "Correction rules:\n- " + "\n- ".join(lines)


def format_delete_correction_rule(result: dict) -> str:
    if not result:
        return "Correction rule deleted."
    return f"Deleted rule for merchant: {result.get('merchant', '')}."


def format_update_recurring_payment(result: dict) -> str:
    if not result:
        return "Recurring payment updated."
    return f"Updated recurring payment: {result.get('name', '')}."


def format_remember_fact(result: dict) -> str:
    if not result.get("stored"):
        return "Could not store that fact, bro."
    return "Got it, I'll remember that."


FORMATTERS = {
    Intent.ADD_TRANSACTION: format_add_transaction,
    Intent.ASK_BUDGET: format_budget_status,
    Intent.GOAL_STATUS: format_goal_status,
    Intent.WEEKLY_REVIEW: format_weekly_summary,
    Intent.PERIOD_SUMMARY: format_period_summary,
    Intent.COMPARE_SUMMARY: format_compare_summary,
    Intent.ACCOUNT_BALANCES: format_account_balances,
    Intent.SPENDING_ANOMALIES: format_spending_anomalies,
    Intent.CASHFLOW_FORECAST: format_cashflow_forecast,
    Intent.CREATE_GOAL: format_create_goal,
    Intent.CREATE_BUDGET: format_create_budget,
    Intent.UPDATE_GOAL_PROGRESS: format_update_goal_progress,
    Intent.UPDATE_BUDGET: format_update_budget,
    Intent.DELETE_BUDGET: format_delete_budget,
    Intent.CREATE_CATEGORY: format_create_category,
    Intent.LIST_CATEGORIES: format_list_categories,
    Intent.DELETE_ACCOUNT: format_delete_account,
    Intent.LIST_CORRECTION_RULES: format_list_correction_rules,
    Intent.DELETE_CORRECTION_RULE: format_delete_correction_rule,
    Intent.UPDATE_RECURRING_PAYMENT: format_update_recurring_payment,
    Intent.STORE_MEMORY: format_remember_fact,
    Intent.CREATE_ACCOUNT: format_create_account,
    Intent.LIST_ACCOUNTS: format_list_accounts,
    Intent.RECONCILE_ACCOUNT: format_reconcile_account,
    Intent.UPDATE_SETTINGS: format_update_settings,
    Intent.UPDATE_OWNER_PROFILE: format_update_owner_profile,
    Intent.CORRECTION: format_update_transaction,
    Intent.DELETE_TRANSACTION: format_delete_transaction,
    Intent.DELETE_GOAL: format_delete_goal,
}


def format_response(intent: Intent, tool_result: dict | None) -> str:
    if tool_result is None:
        return "Okay, noted."
    formatter = FORMATTERS.get(intent)
    if formatter is None:
        return "Done."
    return formatter(tool_result)
