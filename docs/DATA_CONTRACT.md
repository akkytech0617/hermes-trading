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

## Schema Tables (WP2 implemented)

| Table | Primary Key | Key Columns | Purpose |
|-------|-------------|-------------|---------|
| schema_version | version | version INT | Migration version tracker |
| policies | policy_id (+version) | status, hypothesis, params_json, capital_share | Active/proposed trading hypotheses |
| universe | symbol | kind, status, protected, reason | Watchlist with active/blocked status |
| observations | id (auto) | ts, trade_date, payload_json, source_run_id | Structured research output per trade_date |
| market_flags | id (auto) | ts, kind, symbol, severity, payload_json | Price spikes, session_closed, gateway_down |
| intents | intent_id | trade_date, symbol, side, qty, priority, status, order_style, limit_price, broker_order_id, reason_code | Machine-readable buy/sell intent |
| hold_decisions | id (auto) | ts, trade_date, policy_id, reason_code, context_json | Explicit HOLD/Skip records |
| orders | id (auto) | intent_id, broker_order_id, symbol, side, qty, px, status | Broker order tracking |
| fills | id (auto) | order_id, qty, px, ts | Fill events linked to orders |
| positions | symbol | qty, avg_cost, opened_at, policy_id, status | Open positions with avg_cost |
| improvements | id (auto) | analysis, changes_json, change_class, apply_status, no_change | Versioned policy/universe/param changes |
| loop_runs | id (auto) | trade_date, research_ok, decide_ok, act_ok, measure_ok, improve_ok, completed | Phase-1 loop completion tracking |
| runtime_state | key | value_json | paused, consecutive_no_change, last_heartbeat |

### Intent Status Transitions (server-side enforced)

Allowed transitions:
- `pending` -> `submitted`, `cancelled`
- `submitted` -> `filled`, `rejected`, `cancelled`, `expired`
- Terminal (no outgoing): `filled`, `rejected`, `cancelled`, `expired`

Any transition not in this list raises `ValueError` from `update_intent_status()`.

### Intent Priority Values

| Value | Meaning |
|-------|---------|
| 0 | forced SELL (drawdown) |
| 1 | manual force-close |
| 2 | normal SELL |
| 3 | BUY |

### Indexes

- `idx_intents_status_priority_ts` ON intents(status, priority, ts)
- `idx_intents_symbol_status` ON intents(symbol, status)
- `idx_observations_trade_date` ON observations(trade_date)

## Domain Pure Functions (WP3 implemented)

### Force-close threshold

```python
should_force_close(avg_cost, last_price, threshold_pct=-10.0) -> bool
# pnl_pct = (last_price - avg_cost) / avg_cost * 100
# Returns True when pnl_pct <= threshold_pct
```

### BUY sizing (design doc C5.4)

```text
max_loss_cash = portfolio_value * one_trade_cap (default 5%)
qty_by_risk   = floor(max_loss_cash / (entry_price * hard_dd (default 10%)))
qty_by_cash   = floor(cash * capital_share / entry_price)
result        = max(0, min(qty_by_risk, qty_by_cash))
```

Note: `capital_share` clamps cash allocation only (not the risk cap).
Per-policy risk adjustment is done by lowering `one_trade_cap` at the call site.

### Safety precheck rules (short-circuit order)

1. `qty <= 0` -> Deny
2. Side not BUY/SELL -> Deny
3. Symbol in blocklist (ticker root, `US.` prefix stripped) -> Deny
4. SELL: not held or oversell (qty > held) -> Deny
5. BUY: new symbol when `len(positions) >= max_positions` -> Deny
6. All passed -> Allow

SELL intents are never size-limited by the precheck (notional size does not affect safety).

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
