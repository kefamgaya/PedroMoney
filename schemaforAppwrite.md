# Appwrite Database Schema

Use one Appwrite database, for example `pedro_prod`. This is a single-owner app, so documents do not need `userId` or tenant fields. The backend should only accept Telegram events from the configured owner chat id, then use the Appwrite server SDK to read and write Pedro's private finance data.

> Appwrite is great for this one-user MVP. Keep the schema simple and personal. If analytics gets heavy later, add derived summary collections before adding a separate reporting store.

## Single-Owner Rule

- No tenant id, no `userId` field, no public client writes.
- Telegram boundary: accept updates only when `telegram_chat_id == PEDRO_OWNER_CHAT_ID`. Reject every other chat before calling the agent or Appwrite.
- Appwrite access: the Python backend uses the Appwrite server SDK with API key permissions. Collections can deny client-side create/update/delete.
- An optional Appwrite user account may exist only for dashboard access, not tenancy.
- Telegram webhooks should not write directly as anonymous clients. They call the Python backend, and the backend uses strict validation.

## Collections

| Collection             | Purpose                                                                 | Key Indexes                          |
| ---------------------- | ----------------------------------------------------------------------- | ------------------------------------ |
| `owner_profile`        | Finance profile, currency, timezone, Telegram id, onboarding status.    | `telegramChatId`                     |
| `settings`             | Roast level, quiet hours, check-in frequency, privacy preferences.      | `key`                                |
| `transactions`         | Expenses, income, transfers, adjustments from chat or manual entry.     | `date`, `category`, `type`           |
| `expenses`             | Expense-only mirror collection for direct expense reads and automation.  | `date`, `category`, `merchant`       |
| `income`               | Income-only mirror collection for direct income reads and automation.    | `date`, `category`, `merchant`       |
| `categories`           | Personal and system categories such as food, transport, rent, salary.   | `slug`                               |
| `budgets`              | Weekly, monthly, or custom category budgets.                            | `periodStart`, `periodEnd`           |
| `goals`                | Savings targets, deadlines, priority, current amount, required pace.    | `status`, `deadline`                 |
| `recurring_payments`   | Monthly subscriptions and repeating bills with next due dates.          | `status`, `nextDueDate`              |
| `memories`             | Long-term facts, preferences, financial habits, tone preferences.       | `kind`, `importance`                 |
| `conversation_events`  | Minimal chat events, intent, tool calls, response metadata.            | `createdAt`, `intent`                |
| `scheduled_messages`   | Proactive check-ins, reminders, weekly reports, retries.                | `scheduledFor`, `status`             |
| `audit_logs`           | Important finance mutations and security-sensitive actions.            | `entityType`, `createdAt`            |

## Collection Attributes

### `owner_profile`

```json
{
  "telegramUserId": "string",
  "telegramChatId": "string",
  "displayName": "string",
  "defaultCurrency": "TZS",
  "timezone": "Africa/Dar_es_Salaam",
  "monthlyIncomeEstimate": 1200000,
  "onboardingStatus": "new | active | paused",
  "createdAt": "datetime",
  "updatedAt": "datetime"
}
```

### `settings`

```json
{
  "key": "default",
  "agentName": "Pedro",
  "tone": "bestie",
  "roastEnabled": true,
  "roastLevel": 3,
  "proactiveMessages": true,
  "checkinFrequency": "low | medium | high",
  "quietHoursStart": "22:00",
  "quietHoursEnd": "08:00",
  "dailyDigestTime": "20:30",
  "weeklyReviewDay": "Sunday"
}
```

### `transactions`

```json
{
  "type": "expense | income | transfer | adjustment",
  "amount": 45000,
  "currency": "TZS",
  "categoryId": "food",
  "merchant": "Pizza Hut",
  "date": "2026-06-01",
  "source": "telegram_text | receipt | manual",
  "rawText": "Bro I spent 45k on pizza",
  "confidence": 0.92,
  "notes": "Dinner",
  "isRecurring": false,
  "createdAt": "datetime",
  "updatedAt": "datetime"
}
```

### `expenses`

```json
{
  "type": "expense",
  "amount": 45000,
  "currency": "TZS",
  "categoryId": "food",
  "merchant": "Pizza Hut",
  "date": "2026-06-01",
  "source": "telegram_text | receipt | manual",
  "rawText": "Bro I spent 45k on pizza",
  "confidence": 0.92,
  "notes": "Dinner",
  "isRecurring": false,
  "createdAt": "datetime",
  "updatedAt": "datetime"
}
```

### `income`

```json
{
  "type": "income",
  "amount": 1200000,
  "currency": "TZS",
  "categoryId": "salary",
  "merchant": "Employer",
  "date": "2026-06-01",
  "source": "telegram_text | receipt | manual",
  "rawText": "Bro I got paid 1.2m salary",
  "confidence": 0.95,
  "notes": "June salary",
  "isRecurring": false,
  "createdAt": "datetime",
  "updatedAt": "datetime"
}
```

### `budgets`

```json
{
  "name": "June Food Budget",
  "categoryId": "food",
  "amount": 250000,
  "currency": "TZS",
  "period": "weekly | monthly | custom",
  "periodStart": "2026-06-01",
  "periodEnd": "2026-06-30",
  "warningThreshold": 0.75,
  "hardLimitThreshold": 1.0,
  "status": "active | archived"
}
```

### `goals`

```json
{
  "name": "MacBook",
  "targetAmount": 3000000,
  "currentAmount": 850000,
  "currency": "TZS",
  "deadline": "2026-12-01",
  "priority": "low | medium | high",
  "status": "active | completed | paused",
  "autoContributeAmount": 50000,
  "createdAt": "datetime"
}
```

### `recurring_payments`

```json
{
  "name": "Spotify",
  "type": "expense | income | transfer | adjustment",
  "amount": 15000,
  "currency": "TZS",
  "categoryId": "entertainment",
  "merchant": "Spotify",
  "billingCycle": "weekly | monthly | yearly | custom",
  "intervalCount": 1,
  "startDate": "2026-06-01",
  "nextDueDate": "2026-07-01",
  "lastPaidDate": "2026-06-01",
  "status": "active | paused | cancelled",
  "autoCreateTransaction": true,
  "notes": "Family plan",
  "createdAt": "datetime",
  "updatedAt": "datetime"
}
```

### `memories`

```json
{
  "kind": "preference | goal | habit | fact | boundary",
  "content": "Owner likes light roasts about food delivery.",
  "importance": 4,
  "embedding": "optional float array or external vector id",
  "sourceEventId": "conversation_event_id",
  "expiresAt": null,
  "createdAt": "datetime"
}
```

## Access Model Summary

- Server SDK only, with API key permissions.
- Collections deny client-side create/update/delete.
- Telegram webhook → Python backend → Appwrite server SDK.
- All finance mutations append to `audit_logs`.
