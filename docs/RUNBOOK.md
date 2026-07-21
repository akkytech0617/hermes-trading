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
will be added in WP7 and WP9.
`pause` / `resume` / `runtime once` / `intent add` commands are not provided.

### SQLite verification (WP6)

```bash
# job_runs: job 成功・失敗の追跡
sqlite3 .state/ledger.sqlite3 "SELECT job_name, run_id, status, started_at, finished_at FROM job_runs ORDER BY id DESC LIMIT 20;"

# job error 詳細
sqlite3 .state/ledger.sqlite3 "SELECT job_name, run_id, error_json FROM job_runs WHERE status='failed' ORDER BY id DESC LIMIT 10;"

# observations: Research 成果物
sqlite3 .state/ledger.sqlite3 "SELECT id, trade_date, source_run_id, substr(payload_json,1,80) FROM observations ORDER BY id DESC LIMIT 10;"

# intents: Policy 成果物
sqlite3 .state/ledger.sqlite3 "SELECT intent_id, trade_date, symbol, side, qty, status, order_style, policy_id FROM intents ORDER BY id DESC LIMIT 20;"

# hold_decisions
sqlite3 .state/ledger.sqlite3 "SELECT id, trade_date, policy_id, reason_code FROM hold_decisions ORDER BY id DESC LIMIT 10;"

# account_snapshot (runtime が各 cycle で書き込む)
sqlite3 .state/ledger.sqlite3 "SELECT value_json FROM runtime_state WHERE key='account_snapshot';"

# schema version 確認（3 = WP6 migration 適用済み）
sqlite3 .state/ledger.sqlite3 "SELECT MAX(version) FROM schema_version;"
```

DB パスは環境変数 `TRADE_CORE_DB_PATH` で上書き可能。テスト時や別環境での実行時に使う:

```bash
export TRADE_CORE_DB_PATH=/tmp/test-ledger.sqlite3
trade-core context policy --trade-date 2026-07-21
```
