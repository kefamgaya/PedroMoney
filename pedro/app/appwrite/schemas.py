from dataclasses import dataclass, field
from typing import Any, Literal

AttributeType = Literal["string", "integer", "float", "boolean", "datetime"]
IndexType = Literal["key", "unique", "fulltext"]


@dataclass(frozen=True)
class Attribute:
    key: str
    type: AttributeType
    required: bool = False
    default: Any = None
    size: int | None = None
    array: bool = False


@dataclass(frozen=True)
class Index:
    key: str
    type: IndexType
    attributes: list[str]
    orders: list[str] | None = None


@dataclass(frozen=True)
class CollectionSchema:
    id: str
    name: str
    attributes: list[Attribute] = field(default_factory=list)
    indexes: list[Index] = field(default_factory=list)


SCHEMAS: list[CollectionSchema] = [
    CollectionSchema(
        id="owner_profile",
        name="Owner Profile",
        attributes=[
            Attribute("telegramUserId", "string", required=True, size=64),
            Attribute("telegramChatId", "string", required=True, size=64),
            Attribute("displayName", "string", size=128),
            Attribute("defaultCurrency", "string", size=8, default="TZS"),
            Attribute("timezone", "string", size=64, default="Africa/Dar_es_Salaam"),
            Attribute("monthlyIncomeEstimate", "integer", default=0),
            Attribute("onboardingStatus", "string", size=32, default="new"),
            Attribute("createdAt", "datetime"),
            Attribute("updatedAt", "datetime"),
        ],
        indexes=[
            Index("idx_telegramChatId", "key", ["telegramChatId"]),
        ],
    ),
    CollectionSchema(
        id="settings",
        name="Settings",
        attributes=[
            Attribute("key", "string", size=64, default="default"),
            Attribute("agentName", "string", size=64, default="Pedro"),
            Attribute("tone", "string", size=32, default="bro"),
            Attribute("roastEnabled", "boolean", default=True),
            Attribute("roastLevel", "integer", default=3),
            Attribute("proactiveMessages", "boolean", default=True),
            Attribute("checkinFrequency", "string", size=16, default="medium"),
            Attribute("maxProactivePerDay", "integer", default=4),
            Attribute("quietHoursStart", "string", size=8, default="22:00"),
            Attribute("quietHoursEnd", "string", size=8, default="08:00"),
            Attribute("dailyDigestTime", "string", size=8, default="20:30"),
            Attribute("weeklyReviewDay", "string", size=16, default="Sunday"),
        ],
        indexes=[
            Index("idx_key", "unique", ["key"]),
        ],
    ),
    CollectionSchema(
        id="transactions",
        name="Transactions",
        attributes=[
            Attribute("type", "string", required=True, size=32),
            Attribute("amount", "integer", required=True),
            Attribute("currency", "string", size=8, default="TZS"),
            Attribute("accountId", "string", size=64),
            Attribute("destinationAccountId", "string", size=64),
            Attribute("categoryId", "string", size=64),
            Attribute("merchant", "string", size=128),
            Attribute("date", "datetime", required=True),
            Attribute("source", "string", size=32, default="telegram_text"),
            Attribute("rawText", "string", size=2048),
            Attribute("confidence", "float", default=1.0),
            Attribute("notes", "string", size=1024),
            Attribute("isRecurring", "boolean", default=False),
            Attribute("createdAt", "datetime"),
            Attribute("updatedAt", "datetime"),
        ],
        indexes=[
            Index("idx_date", "key", ["date"], orders=["desc"]),
            Index("idx_account", "key", ["accountId"]),
            Index("idx_category", "key", ["categoryId"]),
            Index("idx_type", "key", ["type"]),
        ],
    ),
    CollectionSchema(
        id="accounts",
        name="Accounts",
        attributes=[
            Attribute("name", "string", required=True, size=128),
            Attribute("type", "string", required=True, size=32),
            Attribute("currency", "string", size=8, default="TZS"),
            Attribute("openingBalance", "integer", default=0),
            Attribute("isDefault", "boolean", default=False),
            Attribute("status", "string", size=16, default="active"),
            Attribute("lastReconciledBalance", "integer", default=0),
            Attribute("lastReconciledAt", "datetime"),
            Attribute("createdAt", "datetime"),
            Attribute("updatedAt", "datetime"),
        ],
        indexes=[
            Index("idx_account_status", "key", ["status"]),
            Index("idx_account_default", "key", ["isDefault"]),
        ],
    ),
    CollectionSchema(
        id="correction_rules",
        name="Correction Rules",
        attributes=[
            Attribute("merchant", "string", required=True, size=128),
            Attribute("txType", "string", size=32),
            Attribute("categoryId", "string", required=True, size=64),
            Attribute("hitCount", "integer", default=1),
            Attribute("createdAt", "datetime"),
            Attribute("updatedAt", "datetime"),
        ],
        indexes=[
            Index("idx_rule_merchant", "key", ["merchant"]),
            Index("idx_rule_category", "key", ["categoryId"]),
        ],
    ),
    CollectionSchema(
        id="expenses",
        name="Expenses",
        attributes=[
            Attribute("type", "string", size=32, default="expense"),
            Attribute("amount", "integer", required=True),
            Attribute("currency", "string", size=8, default="TZS"),
            Attribute("accountId", "string", size=64),
            Attribute("categoryId", "string", size=64),
            Attribute("merchant", "string", size=128),
            Attribute("date", "datetime", required=True),
            Attribute("source", "string", size=32, default="telegram_text"),
            Attribute("rawText", "string", size=2048),
            Attribute("confidence", "float", default=1.0),
            Attribute("notes", "string", size=1024),
            Attribute("isRecurring", "boolean", default=False),
            Attribute("createdAt", "datetime"),
            Attribute("updatedAt", "datetime"),
        ],
        indexes=[
            Index("idx_date", "key", ["date"], orders=["desc"]),
            Index("idx_account", "key", ["accountId"]),
            Index("idx_category", "key", ["categoryId"]),
            Index("idx_merchant", "key", ["merchant"]),
        ],
    ),
    CollectionSchema(
        id="income",
        name="Income",
        attributes=[
            Attribute("type", "string", size=32, default="income"),
            Attribute("amount", "integer", required=True),
            Attribute("currency", "string", size=8, default="TZS"),
            Attribute("accountId", "string", size=64),
            Attribute("categoryId", "string", size=64),
            Attribute("merchant", "string", size=128),
            Attribute("date", "datetime", required=True),
            Attribute("source", "string", size=32, default="telegram_text"),
            Attribute("rawText", "string", size=2048),
            Attribute("confidence", "float", default=1.0),
            Attribute("notes", "string", size=1024),
            Attribute("isRecurring", "boolean", default=False),
            Attribute("createdAt", "datetime"),
            Attribute("updatedAt", "datetime"),
        ],
        indexes=[
            Index("idx_date", "key", ["date"], orders=["desc"]),
            Index("idx_account", "key", ["accountId"]),
            Index("idx_category", "key", ["categoryId"]),
            Index("idx_merchant", "key", ["merchant"]),
        ],
    ),
    CollectionSchema(
        id="categories",
        name="Categories",
        attributes=[
            Attribute("slug", "string", required=True, size=64),
            Attribute("label", "string", required=True, size=128),
            Attribute("icon", "string", size=64),
            Attribute("kind", "string", size=16, default="expense"),
            Attribute("isSystem", "boolean", default=False),
            Attribute("createdAt", "datetime"),
        ],
        indexes=[
            Index("idx_slug", "unique", ["slug"]),
        ],
    ),
    CollectionSchema(
        id="budgets",
        name="Budgets",
        attributes=[
            Attribute("name", "string", required=True, size=128),
            Attribute("categoryId", "string", required=True, size=64),
            Attribute("amount", "integer", required=True),
            Attribute("currency", "string", size=8, default="TZS"),
            Attribute("period", "string", size=16, default="monthly"),
            Attribute("periodStart", "datetime", required=True),
            Attribute("periodEnd", "datetime", required=True),
            Attribute("warningThreshold", "float", default=0.75),
            Attribute("hardLimitThreshold", "float", default=1.0),
            Attribute("status", "string", size=16, default="active"),
        ],
        indexes=[
            Index("idx_periodStart", "key", ["periodStart"]),
            Index("idx_periodEnd", "key", ["periodEnd"]),
            Index("idx_status", "key", ["status"]),
        ],
    ),
    CollectionSchema(
        id="goals",
        name="Goals",
        attributes=[
            Attribute("name", "string", required=True, size=128),
            Attribute("targetAmount", "integer", required=True),
            Attribute("currentAmount", "integer", default=0),
            Attribute("currency", "string", size=8, default="TZS"),
            Attribute("deadline", "datetime"),
            Attribute("priority", "string", size=16, default="medium"),
            Attribute("status", "string", size=16, default="active"),
            Attribute("autoContributeAmount", "integer", default=0),
            Attribute("createdAt", "datetime"),
        ],
        indexes=[
            Index("idx_status", "key", ["status"]),
            Index("idx_deadline", "key", ["deadline"]),
        ],
    ),
    CollectionSchema(
        id="recurring_payments",
        name="Recurring Payments",
        attributes=[
            Attribute("name", "string", required=True, size=128),
            Attribute("type", "string", required=True, size=32),
            Attribute("amount", "integer", required=True),
            Attribute("currency", "string", size=8, default="TZS"),
            Attribute("accountId", "string", size=64),
            Attribute("categoryId", "string", size=64),
            Attribute("merchant", "string", size=128),
            Attribute("billingCycle", "string", size=16, default="monthly"),
            Attribute("intervalCount", "integer", default=1),
            Attribute("startDate", "datetime", required=True),
            Attribute("nextDueDate", "datetime", required=True),
            Attribute("lastPaidDate", "datetime"),
            Attribute("status", "string", size=16, default="active"),
            Attribute("autoCreateTransaction", "boolean", default=True),
            Attribute("notes", "string", size=1024),
            Attribute("createdAt", "datetime"),
            Attribute("updatedAt", "datetime"),
        ],
        indexes=[
            Index("idx_status", "key", ["status"]),
            Index("idx_nextDueDate", "key", ["nextDueDate"]),
            Index("idx_categoryId", "key", ["categoryId"]),
            Index("idx_billingCycle", "key", ["billingCycle"]),
        ],
    ),
    CollectionSchema(
        id="memories",
        name="Memories",
        attributes=[
            Attribute("kind", "string", required=True, size=32),
            Attribute("content", "string", required=True, size=4096),
            Attribute("importance", "integer", default=3),
            Attribute("embedding", "string", size=8192),
            Attribute("sourceEventId", "string", size=64),
            Attribute("expiresAt", "datetime"),
            Attribute("createdAt", "datetime"),
        ],
        indexes=[
            Index("idx_kind", "key", ["kind"]),
            Index("idx_importance", "key", ["importance"], orders=["desc"]),
        ],
    ),
    CollectionSchema(
        id="conversation_events",
        name="Conversation Events",
        attributes=[
            Attribute("createdAt", "datetime", required=True),
            Attribute("intent", "string", size=64),
            Attribute("userMessage", "string", size=4096),
            Attribute("assistantMessage", "string", size=4096),
            Attribute("toolCalls", "string", size=4096),
            Attribute("responseMetadata", "string", size=2048),
            Attribute("updateId", "string", size=64),
        ],
        indexes=[
            Index("idx_createdAt", "key", ["createdAt"], orders=["desc"]),
            Index("idx_intent", "key", ["intent"]),
            Index("idx_updateId", "key", ["updateId"]),
        ],
    ),
    CollectionSchema(
        id="scheduled_messages",
        name="Scheduled Messages",
        attributes=[
            Attribute("scheduledFor", "datetime", required=True),
            Attribute("status", "string", size=32, default="pending"),
            Attribute("kind", "string", size=32),
            Attribute("payload", "string", size=4096),
            Attribute("sentAt", "datetime"),
            Attribute("error", "string", size=512),
            Attribute("attempts", "integer", default=0),
        ],
        indexes=[
            Index("idx_scheduledFor", "key", ["scheduledFor"]),
            Index("idx_status", "key", ["status"]),
        ],
    ),
    CollectionSchema(
        id="audit_logs",
        name="Audit Logs",
        attributes=[
            Attribute("entityType", "string", required=True, size=64),
            Attribute("entityId", "string", required=True, size=64),
            Attribute("action", "string", required=True, size=32),
            Attribute("changes", "string", size=8192),
            Attribute("actor", "string", size=64, default="pedro-bot"),
            Attribute("createdAt", "datetime", required=True),
        ],
        indexes=[
            Index("idx_entityType", "key", ["entityType"]),
            Index("idx_createdAt", "key", ["createdAt"], orders=["desc"]),
        ],
    ),
]
