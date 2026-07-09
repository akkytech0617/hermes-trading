# Data Contract

Source: `docs/02-architecture-decisions-and-detailed-design.md` Part C (C3, C4).
This file will be expanded as each WP implements its tables.

## trade_date Rule (critical bug-prevention)

All daily queries must use this rule and `session_window(trade_date)` only.
Never use `datetime.now().date()` directly as trade_date.

```text
if 21:00 <= now_jst < 24:00:  trade_date = calendar_today (JST)
if 00:00 <= now_jst < 06:00:  trade_date = calendar_yesterday (JST)
else:                         outside core session; research/improve only or idle
```

```
session_window(trade_date) = [trade_date T21:00:00+09:00, trade_date+1 T06:00:00+09:00]
```

## Intent Status Machine

```
                 +----------+
                 | pending  |<--- Policy/Safety/Human insert
                 +----+-----+
                      | drain picks
                      v
                 +----------+
         +-------|submitted |-------+
         |       +----+-----+       |
         | reject    | fill/partial | expire/cancel
         v            v             v
   +----------+ +----------+ +----------+
   | rejected | | filled   | | cancelled|
   +----------+ | /partial | +----------+
                +----------+
```

Terminal states: `filled`, `rejected`, `cancelled`, `expired`

Intent priorities:
- P0: forced SELL (drawdown)
- P1: manual force-close
- P2: normal SELL
- P3: BUY

Dedup suppression key: `(symbol, side, reason_code, policy_id, trade_date)`

## Schema Tables (WP2 will implement)

| Table | Primary Key | Purpose |
|-------|-------------|---------|
| policies | policy_id (+version) | Active/proposed trading hypotheses |
| universe | symbol | Watchlist with active/blocked status |
| observations | id (auto) | Structured research output per trade_date |
| market_flags | id (auto) | Price spikes, session_closed, gateway_down |
| intents | intent_id | Machine-readable buy/sell intent |
| hold_decisions | id (auto) | Explicit HOLD/Skip records |
| orders | id (auto) | Broker order tracking |
| fills | id (auto) | Fill events linked to orders |
| positions | symbol | Open positions with avg_cost |
| improvements | id (auto) | Versioned policy/universe/param changes |
| loop_runs | id (auto) | Phase-1 loop completion tracking |
| runtime_state | key | paused, consecutive_no_change, last_heartbeat |
| schema_version | single row | Migration version |

## JSON Schemas (WP6 will implement)

### observation (write from Research job)

```json
{
  "schema_version": 1,
  "source_run_id": "string",
  "market": {},
  "symbols": [{"symbol": "US.XXX"}]
}
```

### intents (write from Policy job)

```json
{
  "schema_version": 1,
  "source_run_id": "string",
  "intents": [
    {
      "symbol": "US.XXX",
      "side": "BUY|SELL",
      "qty": 1,
      "limit_price": 0,
      "order_style": "LIMIT|MARKETISH",
      "reason_code": "string",
      "policy_id": "string|null"
    }
  ],
  "holds": [
    {"policy_id": "string|null", "reason_code": "string", "note": "string"}
  ]
}
```
