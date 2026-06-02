# System Architecture

Pedro has four major zones: Telegram interface, Python application services, AI orchestration, and the Appwrite data platform.

## High-Level Flow

```
Telegram User  →  Webhook API  →  Agent Orchestrator  →  Finance Services  →  Appwrite
```

- **Telegram User**: natural chat, commands, buttons, images, voice later.
- **Webhook API**: FastAPI validates Telegram update and idempotency.
- **Agent Orchestrator**: intent routing, tool calls, memory retrieval, personality.
- **Finance Services**: transactions, budgets, goals, insights, summaries.
- **Appwrite**: database, files, owner profile, functions, access rules, logs.

## Component Responsibilities

### Telegram Adapter
- Verifies bot token and update id.
- Normalizes messages into internal events.
- Sends replies, buttons, confirmations, and proactive messages.

### Agent Core
- Classifies intent.
- Retrieves owner context.
- Calls finance tools.
- Applies personality and safety rules.

### Finance Core
- Owns calculations and validations.
- Generates budget status.
- Projects goal progress.
- Detects spending anomalies.

## Python Service Structure

```
pedro/
  app/
    main.py
    config.py
    dependencies.py

    telegram/
      webhook.py
      handlers.py
      keyboards.py
      sender.py

    agent/
      orchestrator.py
      intent_classifier.py
      prompts.py
      personality.py
      memory.py
      safety.py
      tools.py

    finance/
      transactions.py
      budgets.py
      goals.py
      insights.py
      categories.py
      reports.py

    appwrite/
      client.py
      repositories.py
      access_control.py
      migrations.py

    scheduler/
      jobs.py
      proactive.py
      quiet_hours.py

    tests/
      test_transaction_extraction.py
      test_budget_math.py
      test_goal_projection.py
      test_agent_routing.py
```

## Layering Rules

1. `telegram/` knows about internal events; never about Appwrite.
2. `agent/` calls `finance/` tools; never writes to Appwrite directly.
3. `finance/` is the only writer of transactions, budgets, and goals.
4. `appwrite/` wraps the Appwrite SDK and is the only module that imports the SDK.
5. `scheduler/` triggers `finance/` recomputations and `telegram/` sends.

## Stateless Webhook Workers

- Webhook handlers return 200 fast and queue long work.
- Owner context, settings, and memory are reloaded per turn.
- No in-process session state between requests.

## Background Jobs

- Morning greeting, midday check, budget threshold warnings, goal celebrations, weekly review, random bestie check-in.
- All jobs read settings (quiet hours, frequency, roast level) before sending.
- All sends are recorded in `scheduled_messages` for audit and retry.
