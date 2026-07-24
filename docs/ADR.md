# Architecture Decision Records (ADR)

Source: `docs/history/02-architecture-decisions-and-detailed-design.md` Part A.
Contradiction priority: requirements > minimal design > ADR D1-D10 > playbook DoD.

## Decision Summary

| ID | Topic | Decision |
|----|-------|----------|
| D1 | Operation model | **Hybrid** - resident core (deterministic) + Hermes scheduled jobs (AI) |
| D2 | Daemon driver | **Single-process staged loop** (fetch quotes, safety scan, drain queue, heartbeat) |
| D3 | AI-core contract | **SQLite Ledger is the only integration surface** |
| D4 | Policy invocation | **Scheduled jobs only. Runtime never calls LLM.** |
| D5 | Multi-hypothesis | **1 Policy job evaluates all active policies sequentially** |
| D6 | Order types | **BUY=limit / SELL (esp. forced)=market-priority** |
| D7 | Ledger | **SQLite single file** |
| D8 | Repository | **New separate repo. Legacy is a parts catalog for reference/migration.** |
| D9 | Intent-centric | Decision output is an **Intent row**, not Markdown |
| D10 | Safety teeth | -10% forced close / max3 / no short / no lev / SIM-only are **outside LLM** |

## Key Rationale

### D1 Hybrid

- Forced close (-10%) and pending intent drain require continuous scanning
- AI is expensive and has different failure modes; keep it out of the resident process
- Legacy "TradingManager spawns LLM" monolith was the root cause of feedback loop breakage

### D2 Staged loop

One cycle (recommended 60-180s, configurable):

1. health / pause check
2. lightweight reconcile (if needed)
3. fetch quotes (universe + open positions)
4. record price snapshots
5. Safety.scan -> forced SELL intents if needed
6. IntentQueue.drain (priority: forced > sell > buy)
7. order status poll (in-flight)
8. heartbeat + metrics

No AI calls. Policy intents are drained on the next cycle.

### D3 Ledger = only contract

- Research / Policy / Improve / Runtime / Human all read/write SQLite
- File drops are not a formal route (emergency human input goes CLI -> DB)
- "Email prose" and "Slack impressions" are audit aids, not execution inputs

### D10 Safety teeth (LLM-free)

The following are enforced by deterministic code, never by AI:

- SIMULATE-only (REAL requires double-unlock)
- No short selling
- No leverage symbols
- Max 3 concurrent positions
- 1-trade risk cap 5% (provisional)
- Position PnL <= -10% triggers forced SELL intent
