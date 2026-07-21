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

## CLI Commands (current: WP0 stubs)

```bash
trade-core --version       # Print version
trade-core status          # System status (stub, wired in WP5/WP7)
```

Full CLI (runtime run, force-close, stop, approve, rollback,
backup/restore, diagnostics) will be added in WP5, WP7, and WP9.
`pause` / `resume` / `runtime once` / `intent add` commands are not provided.
