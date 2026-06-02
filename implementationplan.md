# Implementation Plan

Build Pedro in phases so the bot becomes useful fast, then gets smarter and more personal without making the finance core messy.

## Roadmap

| Phase | Name                              | Description                                                                                              | Duration  |
| ----- | --------------------------------- | -------------------------------------------------------------------------------------------------------- | --------- |
| P1    | Foundation                        | FastAPI, aiogram, Appwrite SDK, environment config, logging, webhook verification.                       | 1 week    |
| P2    | Appwrite Data Layer               | Collections, indexes, backend access rules, repository classes, audit logs, seed categories.            | 1 week    |
| P3    | Finance MVP                       | Transactions, budgets, goals, summaries, corrections, deterministic calculations.                       | 2 weeks   |
| P4    | Agent Orchestration               | Intent classification, structured extraction, tool calling, memory retrieval, response generation.       | 2 weeks   |
| P5    | Personality and Proactive         | Roast levels, tone settings, scheduler, quiet hours, random check-ins, weekly reviews.                   | 1-2 weeks |
| P6    | Hardening                         | Tests, rate limits, retry logic, monitoring, export/delete flows, security review.                      | ongoing   |

## Phase Goals

### P1 — Foundation
- FastAPI app with `/telegram/webhook`.
- aiogram handlers and sender.
- Appwrite Python SDK configured with API key.
- Environment config, structured logging, webhook secret verification.

### P2 — Appwrite Data Layer
- All 10 collections created with indexes.
- Backend-only access enforced.
- Repository classes for each collection.
- Audit log helper for mutations.
- Seed categories: food, transport, rent, salary, entertainment, savings, other.

### P3 — Finance MVP
- `add_transaction`, `update_transaction`, `delete_transaction` with confirmation.
- `create_budget`, `get_budget_status`, budget recalculation on transaction writes.
- `create_goal`, `get_goal_status`, required-pace projection.
- Corrections and deletion flow with confirmation buttons.

### P4 — Agent Orchestration
- System prompt and personality contract.
- Intent classifier (rule + LLM hybrid acceptable).
- Structured extraction prompts with Pydantic validation.
- Tool registry: `add_transaction`, `get_budget_status`, `get_goal_status`, `get_weekly_summary`, `update_settings`.
- Memory retrieval and writing.
- Response formatter that applies tone safely.

### P5 — Personality and Proactive
- Roast level + tone settings editable from chat.
- Scheduler for greetings, midday checks, threshold warnings, goal celebrations, weekly reviews, random bestie pings.
- Quiet hours and frequency caps.
- All sends recorded in `scheduled_messages` for audit and retry.

### P6 — Hardening
- Unit tests for transaction extraction, budget math, goal projection, agent routing.
- Rate limits on the webhook.
- Retry logic with exponential backoff for outbound Telegram calls.
- Monitoring: webhook latency, agent failures, Appwrite errors.
- Export and delete flows.
- Security review: secret handling, chat id enforcement, audit log integrity.

## First Sprint Checklist

### Backend
- Create FastAPI app with `/telegram/webhook`.
- Configure Appwrite Python SDK.
- Create repository methods for owner profile, settings, transactions, budgets, and goals.
- Add Pydantic models for all finance tool inputs.
- Add audit log helper for mutations.

### Agent
- Create system prompt and personality contract.
- Implement transaction extraction prompt.
- Implement `add_transaction`, `get_budget_status`, and `get_goal_status` tools.
- Add response formatter that applies tone safely.
- Write tests with common user phrases like "spent 25k on lunch".

## Build Recommendation

Start with Telegram + FastAPI + Appwrite Database + deterministic finance tools. Add deeper semantic memory and bank integrations after the expense, budget, goal, and proactive messaging loops feel solid.
