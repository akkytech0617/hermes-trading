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

3. **Runtime daemon must not call LLM/Hermes.**

4. **Hermes jobs must not call OpenD** - write intents/observations via CLI to SQLite only.

## CLI Commands (current: WP0 stubs)

```bash
trade-core --version       # Print version
trade-core status          # System status (stub, wired in WP5/WP7)
```

Full CLI (intent add, runtime once/run, pause/resume, force-close, etc.)
will be added in WP5 and WP7.
