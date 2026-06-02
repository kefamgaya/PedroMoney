# Agent Flow

The agent uses tool calling. The LLM produces structured requests, but the finance services decide whether the request is valid and what the numbers mean.

## Swimlane

| Lane      | Steps                                                                                       |
| --------- | ------------------------------------------------------------------------------------------- |
| User      | Sends message · Confirms correction if needed                                               |
| Telegram  | Webhook update · Reply message                                                              |
| Agent     | Classify intent · Extract transaction JSON · Retrieve memory · Choose tone                 |
| Finance   | Validate amount and category · Save transaction · Recalculate budget · Generate insight    |
| Appwrite  | Read settings · Write transaction · Write audit log · Update memory                        |

## Agent Decision Pipeline

```
1. Normalize input
2. Load owner profile, settings, recent conversation, active budgets, active goals
3. Classify intent:
   - add_transaction
   - ask_budget
   - create_goal
   - update_settings
   - bestie_chat
   - weekly_review
   - correction
4. If finance intent:
   - extract structured payload
   - validate with Pydantic
   - call finance service
   - persist result in Appwrite
5. Retrieve relevant memories
6. Generate response using personality contract
7. Store conversation event and optional memory
8. Send Telegram response
```

## Intent Routing

| Intent             | Trigger examples                              | Primary tools                       |
| ------------------ | --------------------------------------------- | ----------------------------------- |
| `add_transaction`  | "spent 25k on lunch", "got paid 1.2m"         | `add_transaction`                   |
| `ask_budget`       | "how is my food budget?", "can I spend 50k?"  | `get_budget_status`                 |
| `create_goal`      | "save 3m for a MacBook by December"          | `create_goal`, `get_goal_status`    |
| `update_settings`  | "lower the roast", "pause check-ins"          | `update_settings`                   |
| `bestie_chat`      | "how's your day?", "lol"                      | none (personality reply only)       |
| `weekly_review`    | `/review`, Sunday scheduler                   | `get_weekly_summary`                |
| `correction`       | "actually that was 30k, not 25k"              | `update_transaction`                |

## Tool Contracts

### `add_transaction`

```json
{
  "type": "expense",
  "amount": 45000,
  "currency": "TZS",
  "category": "food",
  "merchant": "unknown",
  "date": "2026-06-01",
  "confidence": 0.91
}
```

### `get_spending_insight`

```json
{
  "period": "current_week",
  "categories": ["food", "transport"],
  "include_goal_impact": true,
  "tone": "playful_roast"
}
```

## Personality Contract

```json
{
  "identity": "Pedro",
  "style": "Gen Z, warm, direct, funny, supportive",
  "roast_policy": {
    "target": "spending behavior only",
    "never_target": ["identity", "income level", "family", "religion", "body"],
    "always_include": "one useful next action"
  },
  "financial_policy": {
    "no_guarantees": true,
    "state_assumptions": true,
    "use_deterministic_tools_for_math": true
  }
}
```

## Memory Strategy

- On every turn, fetch top-N memories by recency + importance; semantic search is optional.
- New long-term facts (preferences, habits, boundaries) are written to `memories` with `kind` and `importance`.
- Sensitive or transient facts carry `expiresAt`.
- Embedding is optional; an external vector store can replace the `embedding` field later.

## Safety Boundaries

- No guaranteed investment advice.
- No shaming or abusive roasts.
- No pretending to be a licensed financial advisor.
- Always explain assumptions behind projections.
- Allow export and delete of all data.
- Allow disabling proactive messages and roast mode.
