# Runbook

## Environment Setup

### Python (hermes venv shared)

trade-core shares the Hermes Agent venv (`~/.hermes/hermes-agent/venv/`, Python 3.11).
No separate venv is created.

```bash
cd ~/.hermes/scripts/trade-core
# Install trade-core as editable package into the shared venv
~/.hermes/hermes-agent/venv/bin/pip install -e .
```

After install, the `trade-core` command is available in the venv bin.

### Run tests

```bash
cd ~/.hermes/scripts/trade-core
~/.hermes/hermes-agent/venv/bin/python -m pytest -q

# Exclude live tests (default, OpenD/Hermes/network required):
~/.hermes/hermes-agent/venv/bin/python -m pytest -q -m "not live"
```

### Configuration

- Default config: `config/default.yaml`
- Blocklist: `config/symbols_blocklist.yaml`
- Holidays: `config/us_market_holidays.json`
- Runtime state DB: `.state/ledger.sqlite3` (created by WP2)

### OpenD scripts (path reference, not copied)

OpenD CLI scripts are referenced from the legacy repository:

```text
~/.hermes/scripts/trading/opend-skills/skills/futuapi/scripts
```

Override via environment variable:

```bash
export OPEND_SCRIPTS_DIR=/custom/path/to/scripts
```

### OpenD Docker start/stop

```bash
# Start (before US market open ~22:30 JST)
~/.hermes/scripts/trade-core/jobs/opend-start.sh

# Stop (during JP business hours when US market is closed)
~/.hermes/scripts/trade-core/jobs/opend-stop.sh
```

Port listening check (do NOT use curl; OpenD is not HTTP):

```bash
ss -tlnp | grep 11111
```

## Critical Warnings

1. **Do NOT run alongside legacy `trading_manager`** - dual order submission risk.
   Before starting trade-core runtime, verify legacy TM is stopped:
   ```bash
   pgrep -af trading_manager || echo "OK: legacy TM not running"
   ```

2. **SIMULATE only** (phase 1). REAL requires double-unlock (config + CLI flag).
   REAL trading lock is maintained; OQ-5 deferred to Phase 3.

3. **Runtime daemon must not call LLM/Hermes.** Ledger updates via Repository API only.

4. **Hermes jobs must not call OpenD** - write intents/observations via CLI to SQLite only.

5. **`pause` / `resume` are abolished.** Normal stop = cron stop + graceful SIGTERM.
   Emergency liquidation = WP9 force-close.

## Runtime Lifecycle

cron が Runtime を開始・停止する。Runtime は SIGTERM 受信時に実行中 cycle を
終えて終了する（graceful shutdown）。

```bash
# Start runtime (via cron or manual)
trade-core runtime run

# Stop runtime (graceful SIGTERM — finishes current cycle)
kill -TERM <runtime_pid>
```

## WP8: OpenD SIM 運用手順

### Cron schedule (OQ-6 解決)

セッション時刻 (21:00-06:00 JST) は `timebase.py` のデータ契約として固定。
監視スケジュールは `jobs/crontab.txt` に分離。

```bash
# crontab 設置
crontab ~/.hermes/scripts/trade-core/jobs/crontab.txt

# 確認
crontab -l
```

スケジュール概要 (JST, 月-金):

| 時刻 | 内容 | スクリプト |
|------|------|-----------|
| 20:50 | OpenD 起動 | `jobs/opend-start.sh` |
| 20:55 | Runtime 起動 | `jobs/runtime-start.sh` |
| 21:05 | Hermes Research job | (Hermes Agent で別途登録) |
| 21:15 | Hermes Policy job | (Hermes Agent で別途登録) |
| 05:30 | Hermes Measure job | (Hermes Agent で別途登録) |
| 05:40 | Hermes Improve job | (Hermes Agent で別途登録) |
| 06:05 | Runtime 停止 | `jobs/runtime-stop.sh` |
| 06:10 | OpenD 停止 | `jobs/opend-stop.sh` |

### Runtime start/stop (手動)

```bash
# 起動 (PID file: .state/runtime.pid)
~/.hermes/scripts/trade-core/jobs/runtime-start.sh

# 停止 (graceful SIGTERM, 30s timeout → SIGKILL)
~/.hermes/scripts/trade-core/jobs/runtime-stop.sh
```

### Pre-flight reconcile check (OQ-2 解決)

Runtime 起動前に broker positions と ledger positions の差異を確認:

```bash
trade-core reconcile check
```

差異 (drift) がある場合:
- drift 銘柄の新規 BUY は Runtime 起動後に reconcile gate でブロックされる
- 差異を推測で自動補完しない
- 旧システムのポジションが残っている場合は、旧 TM で決済するか手動でクリーンする

### 初回起動手順

```bash
# 1. 旧TM停止確認
pgrep -af trading_manager || echo "OK: legacy TM not running"

# 2. OpenD 起動
~/.hermes/scripts/trade-core/jobs/opend-start.sh
ss -tlnp | grep 11111  # listen 確認 (curl は禁止)

# 3. Ledger 初期化
trade-core ledger init

# 4. Pre-flight reconcile
trade-core reconcile check

# 5. Runtime 起動
~/.hermes/scripts/trade-core/jobs/runtime-start.sh

# 6. Hermes job 実行 (Research → Policy → Measure → Improve)
#    各 job は jobs/*_prompt.md に従い Hermes Agent が実行

# 7. Runtime 停止
~/.hermes/scripts/trade-core/jobs/runtime-stop.sh

# 8. OpenD 停止
~/.hermes/scripts/trade-core/jobs/opend-stop.sh
```

### 3-loop acceptance test

```bash
# acceptance run (OpenD SIM で 3 loop を実行)
TRADE_CORE_DB_PATH=~/.hermes/scripts/trade-core/.state/ledger.sqlite3 \
  ~/.hermes/scripts/trade-core/jobs/acceptance_run.sh
```

合格条件 (A1-A6):
- A1: Runtime が schedule どおり開始・終了する
- A2: Broker/Ledger が reconcile 後に一致する
- A3: SIM Intent が Broker の terminal state と Ledger に到達する
- A4: `loop_runs.completed >= 3`
- A5: fatal anomaly, 二重実行, short, leverage, REAL order がない
- A6: Policy 別成績と strategy update 履歴を確認できる

### 通知 (WP8)

通知ファイル (JSONL) は cron 環境変数 `TRADE_CORE_NOTIFY_FILE` で指定:

```bash
# 通知ファイル確認
cat ~/.hermes/scripts/trade-core/.state/notify.jsonl | jq .

# 異常通知がないか確認
grep '"severity":"error"' ~/.hermes/scripts/trade-core/.state/notify.jsonl
```

### Reconcile CLI (WP8)

```bash
# Broker vs Ledger positions の比較
trade-core reconcile check
# 出力: ledger_positions, broker_positions, drift_symbols, drift_count
```

### 稼働切替 (Cutover)

旧 trading_manager 系 (Hermes cron `trd:*`) から trade-core (`tc:*` ジョブ + システム
crontab) への本番切替手順は `jobs/cutover_prompt.md` に集約している。同プロンプトは
Hermes が対話セッションで実行する (cron セッションからは `hermes cron create` がブロック
されるため対話セッションが必須)。手順は 6 ステップ: (1) `trd:*` 7 件の pause、
(2) `tc:research/tc:policy/tc:measure/tc:improve` の `hermes cron create`、
(3) `jobs/crontab.txt` の crontab へのマージ (既存エントリ保持)、(4) OpenD 起動・
reconcile・初期シード投入、(5) 初日検証と `loop_runs.completed >= 3` 合格判定、
(6) ロールバック。詳細・各ステップの検証コマンドは `jobs/cutover_prompt.md` を参照のこと。

## CLI Commands (current)

### Runtime (WP5)

```bash
trade-core --version       # Print version
trade-core status          # System status
trade-core runtime run     # 常駐 loop（cron が開始・停止）
```

### Hermes job contract CLI (WP6)

Hermes Research/Policy jobs が使うコマンド。Ledger のみ読み書きし、Broker/OpenD を
直接呼ばない。

```bash
# Job 用 context を Ledger から構築（Broker 不使用）
trade-core context research --trade-date AUTO
trade-core context policy   --trade-date AUTO

# Research observation を保存（observation.v1.json で検証）
trade-core observation write --file observation.json --trade-date AUTO

# Policy intents/holds を保存（intents.v1.json で検証、BUY clamp、dedup、job_run tracking）
trade-core intents write --file intents.json --trade-date AUTO
```

`--trade-date AUTO`（既定）は `current_trade_date(now_jst())` で解決する。
core session 外（06:00-21:00 JST）は None になり exit 1 になるため、明示的に
`YYYY-MM-DD` を指定すること。

Full CLI (force-close, stop, approve, rollback, backup/restore, diagnostics)
will be added in WP9.
`pause` / `resume` / `runtime once` / `intent add` commands are not provided.

### Measure / Improve CLI (WP7)

Hermes measure / improve job が使うコマンド。Phase 1 では safe improvement のみ自動適用
する。 dangerous は `awaiting_human` のまま残し、 Phase 3 の WP9 operations CLI から承認する。

```bash
# measure: performance_snapshots を再計算し loop_runs.measure_ok を更新
trade-core measure run --trade-date AUTO

# improve propose: 解析して proposal を保存（apply しない）
#   --proposal-file 省略時は no_change の提案を作成し consecutive_no_change を bump
trade-core improve propose --trade-date AUTO
# safe 提案の例 (capital_share 微調整)
cat > proposal.json <<'JSON'
{
  "action": "capital_share_bump",
  "policy_id": "P1",
  "new_capital_share": 0.06,
  "new_hypothesis": "post-trade tune",
  "delta": 0.01
}
JSON
trade-core improve propose --trade-date AUTO --proposal-file proposal.json

# improve apply: safe を原子的に適用。 dangerous は exit 2。
trade-core improve apply --proposal-id N

# improve rollback: applied の safe を取り消す
trade-core improve rollback --improvement-id N
```

`--trade-date AUTO` は `current_trade_date(now_jst())` で解決する。 core session
外（06:00-21:00 JST）は None になり exit 1、 明示 `YYYY-MM-DD` で回避する。

### ブートストラップ（初期シード投入）

`policies` / `universe` テーブルは空の状態では BUY インテントが
"symbol not in universe" / "policy not active" で全てスキップされる。
初期シードは cutover 時に 1 回だけ投入する。

```bash
# 1. policy 初期シード投入（config/seed/initial_policy.json）
trade-core policy upsert --file config/seed/initial_policy.json

# 2. universe 初期シード投入（config/seed/initial_universe.json）
# セクター ETF
trade-core universe add --kind sector_etf XLK XLF XLE XLV XLI
# 大型株
trade-core universe add --kind stock AAPL MSFT NVDA AMZN GOOGL

# 3. 投入確認
trade-core policy list
trade-core universe list
trade-core context policy --trade-date AUTO
```

投入後の確認ポイント:
- `policy list` で `p1` version `1` が `active` であること
- `universe list` で 10 銘柄が `active` であること
- `context policy` で `active_policies` と `open_slots` が表示されること

これは one-time step である。以降の policy 更新は `improve apply`、
universe 変更は `universe add` / `universe remove` で運用する。

### SQLite verification (WP6 + WP7)

```bash
# WP6: job_runs: job 成功・失敗の追跡
sqlite3 .state/ledger.sqlite3 "SELECT job_name, run_id, status, started_at, finished_at FROM job_runs ORDER BY id DESC LIMIT 20;"

# WP6: job error 詳細
sqlite3 .state/ledger.sqlite3 "SELECT job_name, run_id, error_json FROM job_runs WHERE status='failed' ORDER BY id DESC LIMIT 10;"

# WP6: observations: Research 成果物
sqlite3 .state/ledger.sqlite3 "SELECT id, trade_date, source_run_id, substr(payload_json,1,80) FROM observations ORDER BY id DESC LIMIT 10;"

# WP6: intents: Policy 成果物
sqlite3 .state/ledger.sqlite3 "SELECT intent_id, trade_date, symbol, side, qty, status, order_style, policy_id FROM intents ORDER BY id DESC LIMIT 20;"

# WP6: hold_decisions
sqlite3 .state/ledger.sqlite3 "SELECT id, trade_date, policy_id, reason_code FROM hold_decisions ORDER BY id DESC LIMIT 10;"

# WP6: account_snapshot (runtime が各 cycle で書き込む)
sqlite3 .state/ledger.sqlite3 "SELECT value_json FROM runtime_state WHERE key='account_snapshot';"

# schema version 確認（4 = WP7 migration 適用済み）
sqlite3 .state/ledger.sqlite3 "SELECT MAX(version) FROM schema_version;"

# WP7: trades (SELL 完了ごとの実現損益)
sqlite3 .state/ledger.sqlite3 "SELECT intent_id_open, intent_id_close, symbol, qty, entry_px, exit_px, pnl_abs, pnl_pct, exit_reason FROM trades ORDER BY id DESC LIMIT 10;"

# WP7: performance_snapshots (Policy/version 別日次集計)
sqlite3 .state/ledger.sqlite3 "SELECT trade_date, policy_id, policy_version, realized_pnl, trade_count, win_count, loss_count, win_rate FROM performance_snapshots ORDER BY trade_date DESC LIMIT 10;"

# WP7: loop_runs (5 step 完了追跡)
sqlite3 .state/ledger.sqlite3 "SELECT trade_date, research_ok, decide_ok, act_ok, measure_ok, improve_ok, completed FROM loop_runs ORDER BY trade_date DESC LIMIT 10;"

# WP7: improvements (safe / dangerous / awaiting_human / applied / rolled_back)
sqlite3 .state/ledger.sqlite3 "SELECT id, change_class, apply_status, no_change, trade_date FROM improvements ORDER BY id DESC LIMIT 10;"

# WP7: consecutive_no_change
sqlite3 .state/ledger.sqlite3 "SELECT value_json FROM runtime_state WHERE key='consecutive_no_change';"
```

DB パスは環境変数 `TRADE_CORE_DB_PATH` で上書き可能。テスト時や別環境での実行時に使う:

```bash
export TRADE_CORE_DB_PATH=/tmp/test-ledger.sqlite3
trade-core context policy --trade-date 2026-07-21
trade-core measure run --trade-date 2026-07-21
trade-core improve propose --trade-date 2026-07-21
```

## Notify (WP7)

Anomaly / no_change 5回連続 / reconcile drift は LoggingNotifier (stdout + logging) で
JSON 1行を出力する。 Test やローカル運用では `TRADE_CORE_NOTIFY_FILE=/path/notif.jsonl` を
指定すると LoggingNotifier + FileNotifier の CompositeNotifier が自動選択され、 JSONL に
追記される。 Slack 送信は Phase 1 では実装しない（ OQ-5 と同様の deferred）。
