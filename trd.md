# Technical Requirements Document

The TRD separates deterministic finance logic from AI-generated language. The AI can interpret and explain, but money calculations must be done by trusted services.

## Functional Requirements

- Telegram webhook endpoint must process messages within 3 seconds or queue work.
- All finance writes require validated structured payloads (Pydantic models).
- Transactions can be corrected, deleted, categorized, and audited.
- Budgets and goal projections are calculated server-side, never by the LLM.
- Proactive messages respect quiet hours and frequency limits.
- Owner profile, settings, and memory are loaded on every agent turn.
- Agent emits structured tool calls; finance services decide validity and meaning.

## Non-Functional Requirements

- Encrypt sensitive secrets and avoid storing bank credentials.
- Appwrite access designed for one trusted owner account; backend-only writes.
- Use idempotency keys for Telegram updates and transaction creation.
- Log agent decisions without storing unnecessary private content.
- Webhook workers are stateless so they can restart or scale without losing state.
- Time budget: webhook response ≤ 3s; heavy work is queued.
- Observability: structured logs, audit trail for finance mutations.

## Recommended Stack

| Layer             | Technology                                              | Reason                                                                  |
| ----------------- | ------------------------------------------------------- | ----------------------------------------------------------------------- |
| Bot interface     | Telegram Bot API + aiogram                              | Async Python, webhook support, strong handler patterns.                 |
| API backend       | FastAPI                                                 | Fast Python service with typed Pydantic schemas.                        |
| Backend platform  | Appwrite                                                | Database, owner profile, backend access, storage, functions, realtime.  |
| AI orchestration  | Tool-calling LLM agent                                  | Routes between finance tools, memory, personality, and summaries.       |
| Background jobs   | APScheduler, Celery, or Appwrite Functions              | Runs proactive check-ins, weekly summaries, reminders, and retries.     |
| Vector memory     | Appwrite collection with embeddings, or external vector | MVP can start simple; upgrade if semantic memory grows.                 |
| Validation        | Pydantic                                                | Typed finance tool inputs and webhook payloads.                         |
| Secrets           | Environment variables or Appwrite secrets               | Never commit tokens or API keys.                                        |

## Boundaries

- The LLM is never trusted to compute totals, remaining budgets, or goal pace. It proposes structured payloads; finance services compute and persist.
- The Telegram adapter is the only entry point that accepts user input.
- Appwrite collections are written by the Python backend only; client-side create/update/delete is denied.
- The owner is identified by `telegram_chat_id`; any other chat id is rejected before reaching the agent or Appwrite.

## Error Handling

- Webhook must return 200 quickly; failures inside the agent pipeline are logged and surfaced to the owner via a follow-up message.
- Retries for outbound Telegram calls use exponential backoff with a maximum attempt count.
- All finance mutations are idempotent: a duplicate `update_id` or duplicate transaction payload does not create a second record.
