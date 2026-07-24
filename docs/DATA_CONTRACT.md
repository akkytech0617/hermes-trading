# Data Contract

Source: `docs/history/02-architecture-decisions-and-detailed-design.md` Part C (C3, C4).
This file will be expanded as each WP implements its tables.

## DB Path Resolution (WP6)

`config/default.yaml` の `ledger.db_path` が既定の DB パス。
環境変数 `TRADE_CORE_DB_PATH` を設定すると config より優先して上書きする
（`config.load_config()` で解決）。テストやジョブ実行で別 DB を指定するのに使う。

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
| job_runs (WP6 implemented) | id (auto) | job_name, run_id, started_at, finished_at, status, error_json | Hermes job start/success/fail/structured error tracking |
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

## BUY Clamp Contract (WP5 + WP6, both stages implemented)

BUY 数量は2段階で `max_qty_for_buy` へクランプする。両段階とも実装済み:

1. **Intent 保存時（WP6 実装済み）**: `intents write` 検証で BUY qty を
   `max_qty_for_buy(portfolio_value, cash, entry_price, one_trade_cap, hard_dd, capital_share)`
   へクランプまたは拒否。`account_snapshot` が無い場合は fail-open（クランプせず
   note のみ、最終防御は WP5 drain-time クランプ）。クランプ後 qty <= 0 の場合は保存を skip。
2. **発注直前（WP5 実装済み）**: Runtime drain が BUY Intent の qty を発注前に再クランプ。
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

## loop_runs.completed Contract (WP7 implemented)

`loop_runs.completed` は Research、Decide、Act、Measure、Improve の 5 step が
揃った場合だけ更新される。5項目の更新後に `update_loop_step()` で自動再計算し、
呼び出し側の任意操作にしない。

| step | 何が True を返すか |
|------|-------------------|
| `research_ok` | `observations` に `trade_date >= D` が 1 件以上ある |
| `decide_ok` | `intents` または `hold_decisions` に `trade_date >= D` が 1 件以上ある |
| `act_ok` | `trade_date <= D` で `status in ('pending','submitted')` が 0 件 |
| `measure_ok` | `measure run --trade-date D` が成功 (`act_ok` も True である必要あり) |
| `improve_ok` | `improvements` に `trade_date=D` の行がある (no_change=1 でも可) |

## safe Improvement Contract (WP7 implemented)

`apply_safe_improvement(improvement_id)` は:

- `change_class == 'safe'` かつ `apply_status == 'pending'` を要求する
- `BEGIN IMMEDIATE` で:
  1. `policies (policy_id=before.policy_id, version=before.version)` を `superseded` に更新
  2. `policies` に新 version を active で UPSERT (`parent_version=old_version`)
  3. `improvements.apply_status` を `applied` に更新
- 失敗時は `ROLLBACK`。`apply_status` は `pending` のまま。
- 戻り値: `"applied"` / `"skipped_non_safe"` / `"skipped_not_pending"` /
  `"skipped_no_target"`

`rollback_improvement(improvement_id)` は `apply_status == 'applied'` のみ対象。
`before_json` の内容で旧 version を `active` 復元、新 version を `superseded` にして
`improvements.apply_status` を `rolled_back` に更新する。

## dangerous Improvement Contract (WP7 implemented)

`classify_improvement_change()` が次を dangerous と判定する:

- `{"dangerous": True}`
- `{"action": "retire_policy"}`
- `{"action": "capital_share_bump", "delta": d}` で `|d| > 0.05`

`propose_improvement()` は dangerous を `apply_status='awaiting_human'` で保存し、
自動適用しない。`trade-core improve apply --proposal-id N` も dangerous に対し
`exit 2` で拒否する。承認は Phase 3 の WP9 operations CLI で実施。

## trades Contract (WP7 implemented)

`record_fill()` の同一トランザクション内で、SELL intent が完全に約定し
`positions.qty == 0` に遷移した瞬間に `_record_trade_on_sell_close_tx()` が
`trades` 行を作成する。

| カラム | 値 |
|--------|----|
| `intent_id_open` | 同 symbol/policy 帰属の最も古い `status='filled'` の BUY intent |
| `intent_id_close` | 当該 SELL intent |
| `entry_px` | BUY 起点の fills の加重平均価格 (qty × px を sum / qty を sum) |
| `exit_px` | SELL fills の加重平均価格 |
| `qty` | 実約定数量 (partial SELL には作らない、full close のみ) |
| `pnl_abs` | `(exit_px - entry_px) * qty` |
| `pnl_pct` | `(exit_px - entry_px) / entry_px * 100` |
| `holding_seconds` | `strftime('%s','now') - strftime('%s', opened_at, '-9 hours')` |
| `exit_reason` | SELL intent の `reason_code` |
| `policy_id` / `policy_version` | SELL intent 帰属 (起点 BUY と一致) |

起点 BUY が同 policy で見つからない場合、`market_flag('trade_origin_missing')`
を残し、`trades` 行は作らない。

## performance_snapshots Contract (WP7 implemented)

`compute_performance_for_day(trade_date)` が `trades` を `(policy_id, policy_version)` で
集計し、`performance_snapshots` に UPSERT する。`UNIQUE (trade_date, policy_id, policy_version)`
制約で重複保存を禁止。

| カラム | 値 |
|--------|----|
| `realized_pnl` | `SUM(pnl_abs)` |
| `trade_count` | `COUNT(*)` |
| `win_count` | `SUM(CASE WHEN pnl_abs > 0 THEN 1 ELSE 0 END)` |
| `loss_count` | `SUM(CASE WHEN pnl_abs <= 0 THEN 1 ELSE 0 END)` |
| `win_rate` | `win_count / trade_count * 100` (trade_count=0 の時は 0) |

`measure run --trade-date D` CLI が `compute_performance_for_day` を呼び出し、
成功時に `loop_runs.measure_ok=1` を設定 (`act_ok` も True なら)。

## consecutive_no_change Contract (WP7 implemented)

`runtime_state['consecutive_no_change']` は JSON `{"count": N}` で保存し、
`insert_no_change_improvement()` の呼び出しで `N=N+1`、明示的な
`reset_consecutive_no_change()` で `N=0` に戻す。

`propose_improvement()` が `change_class='safe'` で保存し、
`get_consecutive_no_change() >= 5` のとき `notify(no_change_5x)` を発火し、
`reset_consecutive_no_change()` でリセットする。

## notify Contract (WP7 implemented)

`Notifier.send(event) -> bool` プロトコルを満たす任意のオブジェクトが
`trade-core improve propose` などのコマンド内で `safe_send(notifier, event)` 経由で
呼ばれ、戻り値 (bool) だけが呼び出し側に伝わる。`send()` 内の例外は握り潰され、
メインルーチン (measure / improve) は通知障害で停止しない。

実装:

- `LoggingNotifier`: 標準 logging と stdout に JSON 1 行
- `FileNotifier`: JSONL 形式でファイル追記
- `CompositeNotifier`: 複数 Notifier を束ね、いずれかが True なら success
- `default_notifier()`: `TRADE_CORE_NOTIFY_FILE` 環境変数があれば FileNotifier を追加

Slack 送信は WP7 では実装しない (OQ-5 と同様の deferred)。

## job_runs Contract (WP6 implemented)

Hermes job の開始・成功・失敗・構造化エラーを `job_runs` に記録する。
job 成功・失敗を `job_runs` と JSON error から追跡できる。

`job_name` は CHECK 制約で `research|policy|measure|improve` のいずれかに限定される。
`status` は `running|success|failed` のいずれか。開始時は `running`、
`finish_job_run(job_run_id, status, error_json)` で終了状態を記録する。
`start_job_run(job_name, run_id) -> int` が job_run_id を返す。
Policy `intents write` は job_run を開始・終了記録し、検証失敗時は
`failed` + error_json で記録してから例外を再送出する。

マイグレーション: `ledger/migrations/003_jobs.sql`（schema_version 3）。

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

## account_snapshot Contract (WP6 implemented)

Runtime は各 cycle で `{cash, portfolio_value, ts, cycle_id}` を
`runtime_state["account_snapshot"]` へ JSON で書き込む。

- `cash`: broker.cash() の値
- `portfolio_value`: cash + market_value（建玉評価額）
- `ts`: スナップショット時刻
- `cycle_id`: 当該 cycle の UUID

Policy `intents write` はこのスナップショットを `runtime_state` から読み出し、
BUY clamp（`max_qty_for_buy`）の portfolio_value / cash 入力に使う。
**スナップショットが無い場合は fail-open**: クランプを skip し note に記録する。
最終防御は WP5 drain-time クランプが担う。

## context CLI Contract (WP6 implemented)

`context research|policy` は Ledger からのみ context を構築する（Broker を直接呼ばない）。

- `context research`: universe、observations、market_flags を表示
- `context policy`: active policies、open positions、risk 情報、account_snapshot を表示

`--trade-date <YYYY-MM-DD>` で明示指定、または `--trade-date AUTO`（既定）で
`current_trade_date(now_jst())` を呼ぶ。AUTO が core session 外で None になった場合は
エラーメッセージを出して exit 1。

## observation write Contract (WP6 implemented)

`research/contract.py::save_observation(repo, trade_date, data) -> int` が
observation を保存する。

パイプライン: JSON Schema 検証（`research/schemas/observation.v1.json`） ->
`repo.insert_observation(trade_date, payload_json, source_run_id)` ->
observation id を返す。job_run は呼び出し側（CLI）で tracking する。

## intents write Contract (WP6 implemented)

`policy/contract.py::write_intents(repo, trade_date, data, settings, account_snapshot, run_id) -> WriteResult`
が Intent/HOLD 保存のフルパイプラインを実行する。

パイプライン（単一トランザクション内）:

1. `start_job_run("policy", run_id)` で job_run 開始を記録
2. JSON Schema 検証（`policy/schemas/intents.v1.json`）。失敗時は
   `finish_job_run(failed, error_json)` してから例外を再送出
3. `BEGIN IMMEDIATE` トランザクション開始
4. holds 処理: policy_id が active か確認 -> `insert_hold_decision`
5. intents 処理（各 intent について順に）:
   - symbol 正規化（`normalize_symbol`）
   - semantic check: BUY は LIMIT 必須 + limit_price > 0、SELL は LIMIT or MARKETISH
   - universe / open position チェック（新規 BUY は universe or 既存 position のみ）
   - policy version 解決（`get_active_policy_version`）
   - position ownership チェック（`get_symbol_owner`、別 Policy 所有なら skip）
   - `precheck_intent`（Safety ルール、blocklist、max_positions、oversell）
   - BUY clamp（fail-open: `account_snapshot` 無い場合は skip、ある場合は
     `max_qty_for_buy` へクランプ。qty 0 以下は skip）
   - dedup: `insert_intent` が `idx_intents_dedup_active` で重複拒否
     （`IntegrityError` を catch して skip）
   - batch_positions へ反映（同一トランザクション内で連続 intent の一貫性）
6. `COMMIT`。例外時は `ROLLBACK` + `finish_job_run(failed)` + 例外再送出
7. 成功時は `finish_job_run(success)`

`WriteResult` は `inserted`、`holds`、`clamped`、`skipped`（理由付きリスト）、
`job_run_id` を返す。全ての hold/intent 処理は単一トランザクションで atomic。

## JSON Schemas (WP6 implemented)

JSON Schema ファイルは draft-07 形式で `schema_version=1`。パッケージデータとして
バンドルされ、`jsonschema>=4,<5` ライブラリで検証する。

- `src/trade_core/research/schemas/observation.v1.json`
- `src/trade_core/policy/schemas/intents.v1.json`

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

## WP8: OpenD SIM Mapping Contract (WP8)

### OpenDBroker → LEGACY script mapping

| メソッド | LEGACY スクリプト | 引数 | レスポンス形式 |
|----------|-------------------|------|----------------|
| `quotes()` | `quote/get_snapshot.py` | positional args `US.XXX US.YYY --json` | `{"data": [{"code", "last_price"}]}` |
| `place()` | `trade/place_order.py` | `--code --side --quantity --price --trd-env SIMULATE --json` | `{"order_id", "status"}` |
| `poll_order()` | `trade/get_orders.py` | `--market US --trd-env SIMULATE --json` (全注文取得 → filter) | `{"orders": [{"order_id", "status", "dealt_qty", "dealt_avg_price"}]}` |
| `cancel()` | `trade/cancel_order.py` | `--order-id X --trd-env SIMULATE --market US --json` | `{"status": "cancelled"}` |
| `positions()` | `trade/get_portfolio.py` | `--market US --trd-env SIMULATE --json` | `{"funds": {"cash"}, "positions": [{"code", "qty", "average_cost"}]}` |
| `cash()` | `trade/get_portfolio.py` | 同上 | `funds.cash` を抽出 |

フィールドマッピング: `dealt_qty` → `filled_qty`, `dealt_avg_price` → `avg_px`, `last_price` → `last`

### Cron schedule (OQ-6 解決)

セッション時刻 (21:00-06:00 JST) は `timebase.py` のデータ契約として固定。
監視スケジュールは `jobs/crontab.txt` に分離。

### Reconcile check (OQ-2 解決)

`trade-core reconcile check` が broker positions と ledger positions を比較し、
drift を JSON で出力する。drift がある銘柄の新規 BUY は Runtime の
reconcile gate でブロックされる。差異を推測で自動補完しない。
