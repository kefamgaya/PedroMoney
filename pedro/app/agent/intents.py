from enum import Enum


class Intent(str, Enum):
    ADD_TRANSACTION = "add_transaction"
    ASK_BUDGET = "ask_budget"
    CREATE_GOAL = "create_goal"
    UPDATE_GOAL_PROGRESS = "update_goal_progress"
    UPDATE_SETTINGS = "update_settings"
    BESTIE_CHAT = "bestie_chat"
    WEEKLY_REVIEW = "weekly_review"
    PERIOD_SUMMARY = "period_summary"
    CORRECTION = "correction"
    GOAL_STATUS = "goal_status"
    DELETE_TRANSACTION = "delete_transaction"
    DELETE_GOAL = "delete_goal"
    ADD_RECURRING_PAYMENT = "add_recurring_payment"
    LIST_RECURRING_PAYMENTS = "list_recurring_payments"
    MARK_RECURRING_PAID = "mark_recurring_paid"
    DELETE_RECURRING_PAYMENT = "delete_recurring_payment"
    STORE_MEMORY = "store_memory"
    UNKNOWN = "unknown"


COMMAND_TO_INTENT: dict[str, Intent] = {
    "/expense": Intent.ADD_TRANSACTION,
    "/income": Intent.ADD_TRANSACTION,
    "/budget": Intent.ASK_BUDGET,
    "/goals": Intent.GOAL_STATUS,
    "/goal": Intent.GOAL_STATUS,
    "/settings": Intent.UPDATE_SETTINGS,
    "/review": Intent.WEEKLY_REVIEW,
    "/weekly": Intent.WEEKLY_REVIEW,
    "/summary": Intent.PERIOD_SUMMARY,
    "/recurring": Intent.LIST_RECURRING_PAYMENTS,
    "/subscriptions": Intent.LIST_RECURRING_PAYMENTS,
}
