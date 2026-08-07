<p align="center">
  <img src="https://img.shields.io/badge/Pedro-AI%20Finance%20Agent-6C5CE7?style=for-the-badge&logo=data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHdpZHRoPSI0MCIgaGVpZ2h0PSI0MCIgdmlld0JveD0iMCAwIDQwIDQwIj48cGF0aCBkPSJNMjAgM0wzIDExdjE0YzAgMTAgMTcgMTcgMTcgMTdzMTctNyAxNy0xN1YxMUwyMCAzeiIgZmlsbD0iI0ZGRiIvPjwvc3ZnPg==" alt="Pedro">
</p>

<h1 align="center">Pedro</h1>

<p align="center">
  <em>Telegram-first personal finance AI agent — bro mode, real-time, self-hosted.</em>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/aiogram-26A5E4?style=flat-square&logo=telegram&logoColor=white" alt="Telegram">
  <img src="https://img.shields.io/badge/Appwrite-FD366E?style=flat-square&logo=appwrite&logoColor=white" alt="Appwrite">
  <img src="https://img.shields.io/badge/Qdrant-000000?style=flat-square&logo=qdrant&logoColor=white" alt="Qdrant">
  <img src="https://img.shields.io/badge/OpenAI-412991?style=flat-square&logo=openai&logoColor=white" alt="OpenAI">
  <img src="https://img.shields.io/badge/Docker-2496ED?style=flat-square&logo=docker&logoColor=white" alt="Docker">
  <img src="https://img.shields.io/badge/Coolify-000000?style=flat-square&logo=coolify&logoColor=white" alt="Coolify">
  <img src="https://img.shields.io/badge/Pydantic-E92063?style=flat-square&logo=pydantic&logoColor=white" alt="Pydantic">
</p>

---

## Overview

Pedro is a **single-owner, Telegram-first AI agent** that tracks personal finances through natural conversation. It uses an LLM brain to understand spending, manage budgets and goals, detect anomalies, forecast cashflow, and learn from corrections — all routed through deterministic finance services with zero hallucination on money math.

**34 tools** across 15 Appwrite collections, designed for self-hosting with Qdrant vector memory.

Pedro is open source under the MIT License. It is built as a single-owner personal finance agent, so self-hosters should use their own Telegram bot, Appwrite project, LLM key, and Qdrant instance.

---

## Architecture

```
Telegram (aiogram) ──► FastAPI Webhook ──► Orchestrator ──► ToolRouter (LLM)
                                         │                      │
                                         ▼                      ▼
                                   Finance Services      Qdrant Memory
                                   (deterministic)       (tiered turns + facts)
                                         │
                                         ▼
                                    Appwrite Backend
                               (15 collections, server SDK)
```

### Key Design Decisions

| Decision | Rationale |
|----------|-----------|
| **LLM is the brain** | No hardcoded intent branches — the model sees schema + live data + tools and decides |
| **Deterministic services** | Money math lives in Python services, never in LLM output |
| **Multi-step planner** | Router can return up to 3 tool steps with placeholder resolution (`$step0`, `$last`) |
| **Tiered memory** | `turn` (raw, 30d TTL) + `fact` (durable, 7d dedup) via Qdrant + text-embedding-3-small |
| **Bro mode** | Gen Z personality, direct, loyal — roasts spending only, never identity/income/family |
| **EAT timezone** | Defaults to Africa/Dar_es_Salaam (UTC+3); all prompts injected with real local time |

---

## Tech Stack

| Layer | Technology | Role |
|-------|-----------|------|
| **Language** | Python 3.11+ | Core runtime |
| **Web Framework** | FastAPI + Uvicorn | REST API & Telegram webhook |
| **Bot Framework** | aiogram 3 | Telegram message handling |
| **Backend DB** | Appwrite 1.7.4 | 15 collections (transactions, accounts, budgets, goals, etc.) |
| **Vector Store** | Qdrant (self-hosted) | Tiered conversation memory (1536-dim embeddings) |
| **LLM** | OpenAI-compatible (gpt-4o, text-embedding-3-small) | Intent routing, tool selection, reply generation |
| **Validation** | Pydantic v2 | Tool input/output schemas, request validation |
| **Infrastructure** | Docker, Coolify | Containerised deployment, CI/CD |
| **Configuration** | pydantic-settings | Environment-based via `.env` |

---

## Tools (34)

### Transactions
| Tool | Description |
|------|-------------|
| `add_transaction` | Log expense, income, transfer, or adjustment |
| `find_transactions` | Search by amount, category, type, merchant, date |
| `update_transaction` | Correct a transaction by ID |
| `delete_transaction` | Remove one transaction |

### Budgets
| Tool | Description |
|------|-------------|
| `create_budget` | Set a spending budget per category |
| `update_budget` | Edit budget name or amount |
| `delete_budget` | Remove a budget |
| `get_budget_status` | Check spent/remaining for active budgets |

### Goals
| Tool | Description |
|------|-------------|
| `create_goal` | Create a new savings goal |
| `update_goal_progress` | Update saved amount on a goal |
| `get_goal_status` | Check progress, pace, deadline |
| `delete_goal` | Remove a goal |

### Recurring Payments
| Tool | Description |
|------|-------------|
| `add_recurring_payment` | Create a scheduled payment/income |
| `update_recurring_payment` | Edit name, amount, category, cycle |
| `list_recurring_payments` | View all scheduled payments |
| `mark_recurring_paid` | Mark paid, auto-create transaction, advance due date |
| `delete_recurring_payment` | Remove a recurring payment |

### Accounts & Wallets
| Tool | Description |
|------|-------------|
| `create_account` | Create a tracked account/wallet |
| `list_accounts` | List active accounts |
| `get_account_balances` | Current or as-of balances |
| `update_account` | Edit account details |
| `delete_account` | Close (soft-delete) an account |
| `reconcile_account` | Adjust to actual observed balance |

### Reports & Analysis
| Tool | Description |
|------|-------------|
| `get_period_summary` | Aggregate spending/income for a day, week, month, or range |
| `get_weekly_summary` | This week's summary with budgets & goals |
| `compare_period_summary` | Compare period vs previous matching period |
| `get_spending_anomalies` | Detect category spikes, merchant jumps, duplicate charges |
| `get_cashflow_forecast` | Project balance from 14-day trailing average expense + scheduled recurring income |

### Categories
| Tool | Description |
|------|-------------|
| `create_category` | Create a custom spending/income category |
| `list_categories` | List all available categories |

### Correction Rules
| Tool | Description |
|------|-------------|
| `list_correction_rules` | View learned merchant→category auto-corrections |
| `delete_correction_rule` | Remove an auto-correction rule |

### Settings & Profile
| Tool | Description |
|------|-------------|
| `update_settings` | Change tone, roast level, proactive prefs |
| `update_owner_profile` | Update display name, timezone, currency |

### Memory
| Tool | Description |
|------|-------------|
| `remember_fact` | Store a durable fact or preference |
| `find_transactions` | Search past transactions (via Qdrant semantic recall) |

---

## Collections (15)

| Collection | Purpose |
|-----------|---------|
| `owner_profile` | Owner identity, timezone, currency |
| `settings` | Tone, roast level, proactive prefs |
| `transactions` | Canonical ledger (expense, income, transfer, adjustment) |
| `accounts` | Tracked wallets/accounts with balance computation |
| `correction_rules` | Merchant→category auto-correction rules |
| `expenses` | Mirror of expense-type transactions |
| `income` | Mirror of income-type transactions |
| `categories` | Transaction category definitions (slug, label, kind) |
| `budgets` | Spending budgets per category per period |
| `goals` | Savings goals with target, deadline, auto-contribution |
| `recurring_payments` | Scheduled bills/income with auto-advance |
| `memories` | Tiered conversation memory (turns + facts) |
| `conversation_events` | Event log for idempotency |
| `scheduled_messages` | Proactive message queue |
| `audit_logs` | Write-audit trail for financial operations |

---

## Setup

### Prerequisites

- Python 3.11+
- Appwrite 1.7.4 instance (self-hosted or Cloud)
- Qdrant instance (self-hosted)
- OpenAI-compatible API key and endpoint

### Installation

```bash
git clone https://github.com/kefamgaya/Pedro.git
cd Pedro
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

### Configuration

Copy `.env.example` to `.env` and fill in:

| Variable | Description |
|----------|-------------|
| `TELEGRAM_BOT_TOKEN` | Bot token from @BotFather |
| `TELEGRAM_WEBHOOK_SECRET` | Secret for webhook verification |
| `PEDRO_OWNER_CHAT_ID` | Your Telegram chat ID |
| `APPWRITE_ENDPOINT` | Appwrite server URL |
| `APPWRITE_PROJECT_ID` | Appwrite project ID |
| `APPWRITE_API_KEY` | Appwrite API key |
| `APPWRITE_DATABASE_ID` | Appwrite database ID |
| `LLM_API_KEY` | OpenAI-compatible API key |
| `LLM_BASE_URL` | OpenAI-compatible base URL |
| `LLM_MODEL` | Chat model name |
| `QDRANT_URL` | Qdrant gRPC endpoint |
| `QDRANT_API_KEY` | Qdrant API key |

### Database Setup

```bash
# Create all 15 collections with attributes and indexes
python -m pedro.app.scripts.setup_appwrite

# Create finance intelligence collections (accounts + correction_rules)
python -m pedro.app.scripts.setup_finance_intelligence

# Seed default categories
python -m pedro.app.scripts.setup_appwrite  # (includes seeding)

# Set up Qdrant collections
python -m pedro.app.scripts.setup_qdrant
```

### Running

```bash
# Development
uvicorn pedro.app.main:app --reload

# Production (Docker)
docker build -t pedro .
docker run -d --env-file .env pedro
```

Check the app is alive:

```bash
curl http://127.0.0.1:8000/healthz
```

### Webhook Setup

Pedro registers the Telegram webhook automatically on startup.

Set one of these before starting the app:

| Variable | Behavior |
|----------|----------|
| `TELEGRAM_WEBHOOK_URL` | Full public webhook URL, for example `https://example.com/api/webhook` |
| `COOLIFY_URL` | Base deploy URL; Pedro appends `/api/webhook` automatically |

The webhook endpoint is:

```text
POST /api/webhook
```

Telegram requests must include the secret header configured by `TELEGRAM_WEBHOOK_SECRET`. Pedro ignores messages from any chat except `PEDRO_OWNER_CHAT_ID`.

For local Telegram testing, expose the app through a tunnel and set `TELEGRAM_WEBHOOK_URL` to the tunnel URL plus `/api/webhook`.

### Using Pedro In Telegram

1. Create a Telegram bot with @BotFather and put its token in `TELEGRAM_BOT_TOKEN`.
2. Set `PEDRO_OWNER_CHAT_ID` to your own Telegram chat ID.
3. Start Pedro with your `.env` loaded.
4. Open your bot in Telegram and send `/start`.
5. Send natural-language finance messages.

Example messages:

```text
spent 12k on lunch
got paid 500k salary today
create a food budget of 200k this month
how much did I spend this week?
show my budget status
create my M-Pesa account with 100k
I actually spent 10k, not 12k
delete that last expense
```

Pedro may ask for confirmation before destructive actions like deleting records.

### Testing

```bash
python -m pytest pedro/app/tests/ -v
```

---

## Scheduler & Proactive Messages

Pedro runs a background scheduler that sends random check-ins, budget warnings, goal celebrations, and weekly reviews. Messages are LLM-generated at dispatch time, not templated. Quiet hours, frequency, and tone are configurable via settings.

| Message Kind | Trigger | Description |
|-------------|---------|-------------|
| `random_checkin` | Random interval | LLM-generated check-in with recent context |
| `threshold_warning` | Budget crossed 75%/100% | Alert when budget is near or over limit |
| `goal_celebration` | Goal completed | Congratulatory message |
| `weekly_review` | Every Sunday | Aggregated weekly summary |

---

## Intelligence Features

| Feature | Description |
|---------|-------------|
| **Multi-tool planning** | Router returns up to 3 steps; placeholders resolve inter-step references |
| **Correction learning** | Merchant→category corrections stored; auto-applied on future matching entries |
| **Anomaly detection** | Category spikes (2x baseline), merchant jumps (1.5x avg), duplicate charges (same day/amount/merchant) |
| **Cashflow forecasting** | 14-day trailing average daily expense × N days, plus scheduled recurring income |
| **Account reconciliation** | Adjust opening balance by delta between computed and actual balance |
| **Comparative reports** | Same-span previous period comparison with deltas |
| **Confirmation gates** | All destructive operations require explicit yes/no |
| **Transaction search** | Find by amount, category, type, merchant, date; candidate selection for vague references |

---

## License

MIT — see [LICENSE](LICENSE).

## Contributing

Issues and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md) before submitting changes that affect credentials, webhook validation, or financial operations.
