# Product Requirements Document

Pedro — a Telegram-first personal finance AI agent.

## Vision

Build a finance companion that feels personal enough to talk to every day and reliable enough to manage sensitive personal finance workflows.

## Target Owner

A single owner: a young professional or student who wants low-friction expense tracking, savings accountability, and a friendlier money coach than traditional finance apps.

The product is designed for one trusted owner account, not multi-tenant.

## Core Jobs

- Log expenses and income from natural language.
- Track budgets by category and period.
- Track savings goals and deadlines.
- Ask questions like "Can I spend this weekend?"
- Receive proactive check-ins and warnings.

## Personality Requirements

- Warm, casual, Gen Z, direct, and supportive.
- Can roast spending behavior when enabled.
- Never attacks identity, income level, family, religion, or body.
- Always pairs jokes with useful financial guidance.

## Personal Success Metrics

- Days per week the owner actually logs money.
- Expense logging completion rate.
- Budget adherence improvement.
- Savings goal progress rate.
- Low correction rate for extracted transactions.

## MVP Scope

| Feature            | MVP Behavior                                                              | Priority |
| ------------------ | ------------------------------------------------------------------------- | -------- |
| Telegram chat      | Receive messages, reply, use commands and inline buttons.                | Must     |
| Expense logging    | Extract amount, category, merchant, date, notes, and confidence.          | Must     |
| Budgets            | Monthly and weekly category budgets with remaining balance.              | Must     |
| Goals              | Create savings goals, track progress, calculate required pace.            | Must     |
| Memory             | Store profile, preferences, goals, tone settings, recurring facts.       | Must     |
| Proactive messages | Scheduled greetings, budget warnings, random check-ins, weekly reviews.  | Should   |
| Roast mode         | User-configurable roast level with safety rules.                          | Should   |
| Receipt OCR        | Upload image and extract transaction data.                                | Later    |

## Out of Scope (MVP)

- Bank account aggregation or open banking integrations.
- Investment recommendations or trading.
- Multi-user support, teams, or shared wallets.
- Voice transcription.
- Receipt OCR (deferred).
