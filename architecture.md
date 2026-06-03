# Pedro Architecture

```mermaid
flowchart TB
    subgraph Telegram["📱 Telegram"]
        TG_MSG["User sends message"]
        TG_REPLY["Pedro replies"]
    end

    subgraph Webhook["🌐 FastAPI Webhook"]
        WH["POST /api/webhook"]
        SEC["Validate secret token"]
        IDEM["Idempotency check\n(Appwrite conversation_events.updateId)"]
        OWNER["Owner chat check"]
    end

    subgraph Orchestrator["🧠 Orchestrator"]
        CTX["ContextLoader.load()"]
        MEM_RECALL["Memory.recall()\n(Qdrant vector search, top_k=5)"]
        ROUTER["ToolRouter.decide()\n(LLM-driven decision)"]
        PLAN["Multi-step planner\n(max 3 steps, $step0/$last)"]
        EXEC["Tool execution\n(Pydantic validated)"]
        CRAFT["_craft_reply()\n(LLM personalities reply)"]
        PERSIST["Persist event + turns"]
    end

    subgraph RouterContext["📋 Router Context (per-message)"]
        SCHEMA["Appwrite schema\n(15 collections, 148 attrs)"]
        LIVE["Live data snapshot\n(categories, accounts,\ntransactions, recurring,\ngoals, budgets)"]
        TOOLS["34 tool schemas\n(name, description, input JSON)"]
        PROFILE["Owner profile\n(name, currency, timezone)"]
        TURNS["Recent conversation\n(last 10 turns)"]
        MEMORIES["Relevant memories\n(facts from Qdrant)"]
        CLOCK["Current datetime\n(owner's timezone, EAT)"]
    end

    subgraph Personality["🎭 Personality Engine"]
        SYS_PROMPT["build_personality_system_prompt()\n(tone, roast level, capabilities)"]
        SAFETY["Safety: sanitize(),\nenforce_never_target(),\nvalidate_financial_policy()"]
        STYLE["style() - bro mode\nGen Z, direct, loyal"]
    end

    subgraph Tools34["🔧 34 Tools by Domain"]
        direction TB
        TXN["Transactions (6)\nadd | find | update | delete\nweekly_summary | period_summary"]
        RECUR["Recurring Payments (5)\nadd | list | mark_paid\nupdate | delete"]
        BGT["Budgets (4)\ncreate | get_status\nupdate | delete"]
        GOAL["Goals (4)\ncreate | get_status\nupdate_progress | delete"]
        ACCT["Accounts (5)\ncreate | list | balances\nreconcile | delete"]
        CAT["Categories (2)\ncreate | list"]
        RPT["Reports (4)\ncompare_period | anomalies\ncashflow_forecast"]
        SETT["Settings/Profile (2)\nupdate_owner_profile\nupdate_settings"]
        CORR["Correction Rules (2)\nlist | delete"]
        MEM["Memory (1)\nremember_fact"]
    end

    subgraph FinanceServices["💰 Finance Services"]
        TXN_SVC["Transactions Service"]
        RECUR_SVC["Recurring Payments Service"]
        BGT_SVC["Budgets Service"]
        GOAL_SVC["Goals Service"]
        ACCT_SVC["Accounts Service"]
        CAT_SVC["Categories Service"]
        CORR_SVC["Correction Rules Service"]
    end

    subgraph MemoryLayer["🗄️ Memory Layer"]
        QDRANT["Qdrant Vector Store\n1536d, text-embedding-3-small\nCOSINE distance"]
        MEM_KIND_TURN["kind='turn'\n30-day TTL\nconversation turns"]
        MEM_KIND_FACT["kind='fact'\ndurable\n7-day dedup"]
        APPWRITE_MEM["Memories Repository\n(Appwrite fallback)"]
    end

    subgraph Appwrite["🗃️ Appwrite (15 Collections)"]
        OWNER_COL["owner_profile"]
        SETT_COL["settings"]
        TXN_COL["transactions"]
        RECUR_COL["recurring_payments"]
        BGT_COL["budgets"]
        GOAL_COL["goals"]
        ACCT_COL["accounts"]
        CAT_COL["categories"]
        CORR_COL["correction_rules"]
        EVT_COL["conversation_events"]
        MEM_COL["memories"]
        SCHED_COL["scheduled_messages"]
        SUB_COL["subscriptions"]
        ANON_COL["anomalies"]
        FORECAST_COL["forecasts"]
    end

    subgraph Proactive["⏰ Proactive Scheduler"]
        SCHED_ENG["Scheduler Engine\n(random intervals)"]
        SCHED_GEN["Message Generator\n(LLM generates content)"]
        SCHED_DISP["Dispatcher\n(sends via bot)"]
    end

    %% Flow
    TG_MSG --> WH
    WH --> SEC
    SEC --> IDEM
    IDEM --> OWNER
    OWNER --> CTX

    CTX --> MEM_RECALL
    CTX --> ROUTER

    MEM_RECALL --> ROUTER

    ROUTER --> RouterContext

    ROUTER -->|"tool + args\nor steps[0..2]\nor null + reply"| PLAN

    PLAN -->|"execute steps"| EXEC
    PLAN -->|"null (chat only)"| CRAFT

    EXEC -->|"tool result"| CRAFT

    EXEC --> FinanceServices
    FinanceServices --> Appwrite

    CRAFT --> Personality
    CRAFT --> PERSIST

    PERSIST -->|"turns"| MEM_KIND_TURN
    PERSIST -->|"event log"| EVT_COL

    MEM_KIND_TURN --> QDRANT
    MEM_KIND_FACT --> QDRANT
    QDRANT --> MEM_RECALL

    APPWRITE_MEM --> MEM_COL

    SCHED_ENG --> SCHED_GEN
    SCHED_GEN --> SCHED_DISP
    SCHED_DISP --> TG_REPLY

    CRAFT --> TG_REPLY

    %% Styling
    classDef telegram fill:#26A5E4,color:#fff
    classDef api fill:#6B5B95,color:#fff
    classDef agent fill:#FF6B35,color:#fff
    classDef tools fill:#00B4D8,color:#fff
    classDef finance fill:#2EC4B6,color:#fff
    classDef memory fill:#8338EC,color:#fff
    classDef data fill:#E63946,color:#fff
    classDef proactive fill:#F4A261,color:#fff
    classDef context fill:#A8DADC,color:#1D3557

    class TG_MSG,TG_REPLY telegram
    class WH,SEC,IDEM,OWNER api
    class CTX,MEM_RECALL,ROUTER,PLAN,EXEC,CRAFT,PERSIST agent
    class TXN,RECUR,BGT,GOAL,ACCT,CAT,RPT,SETT,CORR,MEM tools
    class TXN_SVC,RECUR_SVC,BGT_SVC,GOAL_SVC,ACCT_SVC,CAT_SVC,CORR_SVC finance
    class QDRANT,MEM_KIND_TURN,MEM_KIND_FACT,APPWRITE_MEM memory
    class OWNER_COL,SETT_COL,TXN_COL,RECUR_COL,BGT_COL,GOAL_COL,ACCT_COL,CAT_COL,CORR_COL,EVT_COL,MEM_COL,SCHED_COL,SUB_COL,ANON_COL,FORECAST_COL data
    class SCHED_ENG,SCHED_GEN,SCHED_DISP proactive
    class SCHEMA,LIVE,TOOLS,PROFILE,TURNS,MEMORIES,CLOCK context
```

## Decision Flow

```mermaid
flowchart LR
    USER["User: 'spent 45k on food'"] --> ROUTER
    
    subgraph RouterDecision["LLM Router Decision"]
        ROUTER["LLM sees:\n- message text\n- schema\n- live data\n- tools catalog\n- context\n- memories"]
        ROUTER -->|"confident"| TOOL["{'tool': 'add_transaction',\n 'args': {\"type\": \"expense\",\n           \"amount\": 45000,\n           \"category\": \"food\"}}"]
        ROUTER -->|"multi-step"| PLAN["{'steps': [\n  {'tool': 'find_transactions', ...},\n  {'tool': 'update_transaction', ...}\n]}"]
        ROUTER -->|"chat"| CHAT["{'tool': null,\n 'reply': 'Yo bro...'}"]
    end

    TOOL --> VALIDATE["Pydantic validates args"]
    VALIDATE -->|"pass"| EXEC["Execute tool"]
    VALIDATE -->|"fail"| ERROR["Return error"]

    PLAN --> STEP0["$step0 executes"]
    STEP0 --> STEP1["$step1 uses $step0.id"]
    STEP1 --> STEP2["$last uses $step1.result"]

    EXEC --> REPLY["LLM crafts final reply\n(personality + tone)"]
    CHAT --> REPLY
    ERROR --> REPLY

    REPLY --> USER
```

## Tool Categories Summary

| Domain | Tools | Count |
|--------|-------|-------|
| **Transactions** | add, find, update, delete, weekly_summary, period_summary | 6 |
| **Recurring Payments** | add, list, mark_paid, update, delete | 5 |
| **Budgets** | create, get_status, update, delete | 4 |
| **Goals** | create, get_status, update_progress, delete | 4 |
| **Accounts** | create, list, balances, reconcile, delete | 5 |
| **Reports** | compare_period, anomalies, cashflow_forecast | 3 |
| **Categories** | create, list | 2 |
| **Settings/Profile** | update_owner_profile, update_settings | 2 |
| **Correction Rules** | list, delete | 2 |
| **Memory** | remember_fact | 1 |
| **Total** | | **34** |

## Key Architecture Decisions

- **LLM is the brain** — no hardcoded intent branches; router returns tool call or multi-step plan or chat
- **Deterministic finance services** own all money math — LLM never computes totals
- **Tiered memory**: `turn` (30-day TTL) + `fact` (durable, 7-day dedup) via Qdrant
- **Single-owner**: Telegram chat ID is the security boundary
- **Bro mode**: Gen Z personality configurable via tone (gentle/bro/roast)
- **EAT timezone**: Africa/Dar_es_Salaam default, injected into every prompt
- **Appwrite SDK 20.0.0** with `_call` shim for sync/async compatibility
- **Pydantic validation** on every tool's input before execution
