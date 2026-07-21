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
                 | pending  |<--- Policy/Safety/Human insert (always pending)
                 +----+-----+
                      | drain picks
                      v
                 +----------+
         +-------|submitted |-------+
         |       +----+-----+       |
         | reject    | fill         | expire/cancel
         v            v             v
   +----------+ +----------+ +----------+
   | rejected | | filled   | | cancelled|
   +----------+ +----------+ +----------+
```

Terminal states: `filled`, `rejected`, `cancelled`, `expired`

**部分約定:** `partial` は独立した status ではない。部分約定中は intent は
`submitted` のままで、`SUM(fills.qty)` と `intent.qty` の比較で進捗を導出する。
累積約定数が `intent.qty` に達した時に `submitted -> filled` に遷移する
（`record_fill()` が自動判定する）。

Intent priorities:
- P0: forced SELL (drawdown)
- P1: manual force-close
- P2: normal SELL
- P3: BUY

Dedup suppression key: `(symbol, side, reason_code, policy_id, trade_date)`

**重複抑制はDBが原子的に保証する。** 正規化済み symbol を含む上記キーに対し、
`pending/submitted` のみを対象とする partial unique index
（`idx_intents_dedup_active`）が重複 INSERT を拒否する。
`policy_id` が `NULL` の場合は `COALESCE(policy_id, '__none__')` で代替比較する。
終端状態（filled/rejected/cancelled/expired）は対象外のため、rejected 後の
再投入を許可する。同時 INSERT 競合は `sqlite3.IntegrityError` で呼び出し側へ通知される。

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
| positions | symbol | qty, avg_cost, opened_at, policy_id, policy_version, status | Open positions with avg_cost, attributed to creating Policy/version |
| improvements | id (auto) | analysis, changes_json, change_class, apply_status, no_change | Versioned policy/universe/param changes |
| loop_runs | id (auto) | trade_date, research_ok, decide_ok, act_ok, measure_ok, improve_ok, completed | Phase-1 loop completion tracking |
| runtime_state | key | value_json | consecutive_no_change, last_heartbeat, reconcile_drift_symbols |
| market_snapshots (WP5) | id (auto) | ts, trade_date, symbol, last, payload_json | Runtime price snapshots, separate from Research observations |
| trades (WP7) | id (auto) | intent_id_open, intent_id_close, symbol, qty, entry_px, exit_px, pnl_abs, pnl_pct, holding_seconds, exit_reason, policy_id, policy_version | Realized P&L per SELL with Policy attribution |
| job_runs (WP6) | id (auto) | job_name, run_id, started_at, finished_at, status, error_json | Hermes job start/success/fail/structured error tracking |
| performance_snapshots (WP7) | id (auto) | trade_date, policy_id, policy_version, realized_pnl, trade_count, win_rate | Daily performance aggregation per Policy/version |

### Intent Status Transitions (server-side enforced)

**新規 Intent は必ず `pending` で作成される。** `insert_intent()` に status 引数は
なく、SQL で `'pending'` が固定される。以後の状態遷移は `update_intent_status()`
または `record_fill()` を通じてのみ行う。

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
- `idx_intents_dedup_active` UNIQUE ON intents(symbol, side, reason_code, COALESCE(policy_id,'__none__'), trade_date) WHERE status IN ('pending','submitted')

## Quantity Contract (integer shares only)

全ての数量カラム（`intents.qty`、`orders.qty`、`fills.qty`、`positions.qty`）は
`INTEGER` で、`CHECK (typeof(qty)='integer' AND qty > 0)` 制約を持つ。
`positions.qty` のみクローズ時 0 を許可する（`>= 0`）。

Python 境界でも `_validate_qty()` が `bool`、`float`、0 以下を拒否する。
ドメイン型 `Intent.qty: int`、`PortfolioSnapshot.positions: dict[str, int]`。

## Symbol Normalization

システム内部では銘柄コードを常に `US.<TICKER>` 形式で扱う。
`normalize_symbol()` が全ての入力境界（`insert_intent`、`insert_order`、
`apply_fill_to_position`、`upsert_universe_symbol`、`insert_market_flag`）で
呼ばれる。空文字・`US.` 以外の市場プレフィックス（例: `HK.00700`）は拒否する。

ブロックリスト比較は `ticker_root()` で `US.` を除去して bare ticker と照合する。

## Atomic Fill Recording

`record_fill(order_id, fill_qty, fill_px)` が約定反映の標準 API である。
単一トランザクション（`BEGIN IMMEDIATE`）内で以下を原子的に実行する:

1. fills テーブルに約定行を挿入
2. positions テーブルの建玉を更新
3. orders テーブルの状態を更新（`filled` or `partially_filled`）
4. 累積約定数 >= intent.qty の場合、intent を `filled` に遷移

途中で一つでも失敗すれば `ROLLBACK` し、全操作を開始前の状態へ戻す。
overfill（累積約定数 > intent.qty）と oversell（建玉不足）の両方を事前検証する。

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

1. `qty` not positive integer (bool excluded) -> Deny
2. Side not BUY/SELL -> Deny
3. Symbol in blocklist (ticker root, `ticker_root()` strips `US.`) -> Deny
4. SELL: not held or oversell (qty > held) -> Deny
5. BUY: new symbol when `len(positions) >= max_positions` -> Deny
6. All passed -> Allow

SELL intents are never size-limited by the precheck (notional size does not affect safety).

## Runtime Lifecycle Contract (WP5)

cron が Runtime を開始・停止し、Runtime は SIGTERM 受信時に実行中 cycle を
終えて終了する（graceful shutdown）。`pause` / `resume` は廃止。

Runtime cycle 順序: `quote → reconcile → Safety → intent drain → order poll → heartbeat`

Runtime は LLM を呼ばず、Ledger 更新は Repository API のみに限定する。

## market_snapshots Contract (WP5)

Runtime が記録する価格スナップショットは専用 `market_snapshots` テーブルに保存し、
Research `observations` と分離する。execution snapshot だけでは `research_ok` に
ならない（R10）。

## BUY Clamp Contract (WP5/WP6)

BUY 数量は2段階で `max_qty_for_buy` へクランプする:

1. **Intent 保存時（WP6）**: `intents write` 検証で BUY qty を
   `max_qty_for_buy(portfolio_value, cash, entry_price, ...)` へクランプまたは拒否。
2. **発注直前（WP5）**: Runtime drain が BUY Intent の qty を発注前に再クランプ。
   クランプ後 qty <= 0 の場合は `rejected`。

OQ-1 の BUY 上限は保存時と実行時の両方で強制される。

## Reconcile Drift Contract (WP5)

reconcile 差異は記録し、未解決銘柄の新規 BUY を禁止する。
差異を推測で自動補完しない。`runtime_state` の `reconcile_drift_symbols` に
未解決銘柄を記録し、drain が該当銘柄の BUY Intent を `rejected` に遷移させる。

## Position Ownership Contract (WP5)

Position は建玉を作った Policy/version に帰属させる。
`positions.policy_id` と `positions.policy_version` が帰属を示す。
別 Policy による同一銘柄への買い増しを禁止する（Safety precheck で拒否）。

## loop_runs.completed Contract (WP7)

`loop_runs.completed` は Research、Decide、Act、Measure、Improve の 5 step が
揃った場合だけ更新される。5項目の更新後に自動再計算し、呼び出し側の任意操作にしない。

## Safe/Dangerous Improvement Contract (WP7)

- safe improvement は新しい Policy version として原子的に適用し、旧 version を
  `superseded` にする。rollback 用の before/after data を保存する。
- dangerous improvement は `awaiting_human` に留め、自動適用しない。
  承認は WP9 の operations CLI 経由。

## job_runs Contract (WP6)

Hermes job の開始・成功・失敗・構造化エラーを `job_runs` に記録する。
job 成功・失敗を `job_runs` と JSON error から追跡できる。

## Broker Port Data Contract (WP4 implemented)

Runtime / drain は broker 実装を差し替え可能にするため、``trade_core.broker.port.BrokerPort``
Protocol にのみ依存する。broker/opend を直接 import しない（B4 テストで担保）。

### Dataclass Types (`trade_core.broker.types`)

| Type | Field | Type | Notes |
|------|-------|------|-------|
| `Quote` | symbol | str | 正規化済み `US.<T>` |
| | last | float | 最終価格 |
| | invalid | bool | True → `last<=0`、Safety は skip + flag（RUNTIME）|
| `PlaceOrderRequest` | symbol | str | 正規化済み |
| | side | str | `BUY` / `SELL` |
| | qty | int | 正の整数（bool 除外）|
| | order_style | str | `LIMIT` / `MARKETISH` |
| | limit_price | float \| None | LIMIT 必須・正、None 許容は MARKETISH |
| | reason_code | str | optional |
| | intent_id | str \| None | optional |
| `PlaceOrderResult` | broker_order_id | str | |
| | status | str | `submitted` / `rejected` |
| | note | str | 任意の補足 |
| `OrderStatus` | broker_order_id | str | |
| | status | str | `submitted`/`partially_filled`/`filled`/`rejected`/`cancelled`/`expired` |
| | filled_qty | int | 0 以上（int・bool 除外）|
| | avg_px | float \| None | |
| | note | str | |
| `BrokerPosition` | symbol | str | 正規化済み |
| | qty | int | 0 以上（flat は 0）|
| | avg_cost | float | 0 以上 |

### Exception Hierarchy (`trade_core.broker.errors`)

| Class | 階層 | drain 動作（WP5 で実装） |
|-------|------|--------------------------|
| `BrokerError` | base | catch-all |
| `TransientBrokerError` | transient | intent を `pending` 維持、再試行 |
| `FatalBrokerError` | fatal | intent を `rejected` に遷移 |
| `OrderRejectedError` | fatal | 拒否理由付き |
| `InsufficientCashError` | fatal | 現金不足による BUY 拒否 |
| `UnknownSymbolError` | fatal | ブローカーが ticker 不認識 |
| `OversellBrokerError` | fatal | DB 側で抜け落ちた SELL |
| `MarketClosedError` | transient | セッション再開後に再試行 |

### BrokerPort Protocol (`trade_core.broker.port`)

```python
class BrokerPort(Protocol):
    def quotes(self, symbols: list[str]) -> dict[str, Quote]: ...
    def place(self, req: PlaceOrderRequest) -> PlaceOrderResult: ...
    def cancel(self, broker_order_id: str) -> None: ...
    def poll_order(self, broker_order_id: str) -> OrderStatus: ...
    def positions(self) -> list[BrokerPosition]: ...
    def cash(self) -> float: ...
```

実装:

- `FakeBroker`: 純 Python dict 状態。LIMIT touch 即 fill / 非 touch `submitted` 維持、
  MARKETISH SELL は `last*(1-slip)`、rejects/oversell/insufficient_cash を再現。
- `OpenDBroker`: LEGACY `opend-skills` (place_order.py, get_snapshot.py, get_orders.py,
  cancel_order.py) を `subprocess.run` で呼び出す薄いラッパ。

### Import Graph Rule (B4)

`src/trade_core/` 配下の **非 `broker/` パッケージのモジュール** は
`trade_core.broker.opend` を直接 import してはならない。Runtime / drain は必ず
`BrokerPort` 抽象経由で broker と対話する。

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
