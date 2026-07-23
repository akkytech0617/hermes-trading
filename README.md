# trade-core

Autonomous SIMULATE trading core for Hermes Agent.

**Status:** WP8 complete (OpenD SIM mapping, cron schedule, reconcile CLI, acceptance harness). 409 tests green, 5 live-marker deselected.

## Design docs (start here)

See [`docs/README.md`](docs/README.md).

Implementation agents must follow:

1. [`docs/03-implementation-playbook.md`](docs/03-implementation-playbook.md) — WP order & DoD  
2. [`docs/04-reuse-migration-playbook.md`](docs/04-reuse-migration-playbook.md) — which legacy files to copy/extract and how

## Hard rules

1. **SIMULATE only** unless explicitly unlocked later (phase 1).
2. **Do not** run alongside legacy `trading_manager` with real order submission.
3. Runtime daemon **must not call LLM/Hermes**.
4. Hermes jobs **must not call OpenD** — write intents/observations via CLI → SQLite only.
5. Ledger (SQLite) is the **only** integration surface.
6. コードのコメントと docstring は日本語で記載する（識別子、外部仕様名、コード例は除く）。

## Layout

```
trade-core/
  README.md
  pyproject.toml          # package + pytest config
  config/                 # default.yaml, symbols_blocklist.yaml, holidays
  src/trade_core/         # source package
  jobs/                   # opend-start.sh, opend-stop.sh, future job scripts
  tests/                  # pytest test suite
  docs/                   # requirements, design, playbook, status
  .state/                 # runtime data (ledger.sqlite3, gitignored)
```

## Environment

- **Repository path:** `~/.hermes/scripts/trade-core`
- **Python:** shares the Hermes Agent venv (`~/.hermes/hermes-agent/venv/`, Python 3.11).
  No separate venv is created.
- **Install (editable):**
  ```bash
  cd ~/.hermes/scripts/trade-core
  ~/.hermes/hermes-agent/venv/bin/pip install -e .
  ```
- **Run tests:**
  ```bash
  ~/.hermes/hermes-agent/venv/bin/python -m pytest -q
  ```
- **Lint / format:**
  ```bash
  ~/.hermes/hermes-agent/venv/bin/python -m ruff check .
  ~/.hermes/hermes-agent/venv/bin/python -m ruff format --check .
  ```
- **OpenD scripts:** referenced from legacy path (not copied):
  `~/.hermes/scripts/trading/opend-skills/skills/futuapi/scripts`
  Override via `OPEND_SCRIPTS_DIR` env var.

### Environment variables

| Variable | Purpose | Default |
|----------|---------|---------|
| `TRADE_CORE_DB_PATH` | Override the Ledger SQLite path (config `ledger.db_path`) | `.state/ledger.sqlite3` |
| `OPEND_SCRIPTS_DIR` | Path to legacy OpenD CLI scripts | `~/.hermes/scripts/trading/opend-skills/...` |
| `TRADE_CORE_PYTHON` | Python interpreter for OpenD subprocess calls | hermes venv python |

### Dependencies

- `PyYAML` (config load)
- `jsonschema>=4,<5` (WP6: JSON Schema validation for observation / intents payloads)
- stdlib `sqlite3` (Ledger, no external DB driver)

See [`docs/RUNBOOK.md`](docs/RUNBOOK.md) for full setup and operational details.

## CLI Commands

### Runtime (WP5)

```bash
trade-core runtime run       # 常駐 loop（cron が開始・停止）
trade-core status            # System status
trade-core --version         # Print version
```

### Hermes job contract CLI (WP6)

Hermes Research/Policy jobs use these commands. They read/write Ledger only
(no OpenD, no Broker).

```bash
# Read context for a job prompt (Ledger only)
trade-core context research --trade-date AUTO   # universe, observations, market_flags
trade-core context policy   --trade-date AUTO   # policies, positions, risk, account_snapshot

# Write Research observation (JSON file validated against observation.v1.json)
trade-core observation write --file observation.json --trade-date AUTO

# Write Policy intents/holds (JSON file validated against intents.v1.json)
trade-core intents write --file intents.json --trade-date AUTO
```

`--trade-date AUTO` resolves via `current_trade_date(now_jst())`. Outside the
core session (06:00-21:00 JST) AUTO resolves to None and the command errors
with exit 1. Pass an explicit `YYYY-MM-DD` to override.

See [`docs/RUNBOOK.md`](docs/RUNBOOK.md) for verification examples.

### Measure / Improve CLI (WP7)

Hermes measure / improve jobs use these commands. Phase 1 applies safe
improvements automatically and leaves dangerous ones as `awaiting_human`
(WP9 operations CLI will handle approval).

```bash
# Measure: compute performance_snapshots from trades, update loop_runs.measure_ok
trade-core measure run --trade-date AUTO

# Improve propose: save a proposal (no_change when --proposal-file is omitted)
trade-core improve propose --trade-date AUTO
# Or with a JSON proposal file:
trade-core improve propose --trade-date AUTO --proposal-file proposal.json

# Improve apply: safe proposals are applied atomically (exit 2 = dangerous)
trade-core improve apply --proposal-id N

# Improve rollback: revert an applied safe improvement
trade-core improve rollback --improvement-id N

# Status (DB-backed snapshot)
trade-core status
```

`--trade-date AUTO` resolves via `current_trade_date(now_jst())`. Outside the
core session the command errors with exit 1; pass an explicit `YYYY-MM-DD` to
override.

### Reconcile / WP8 operations

```bash
# Pre-flight: compare broker positions vs ledger positions
trade-core reconcile check

# Runtime lifecycle (cron or manual)
~/.hermes/scripts/trade-core/jobs/runtime-start.sh   # start with PID file
~/.hermes/scripts/trade-core/jobs/runtime-stop.sh    # graceful SIGTERM

# Cron schedule (OQ-6: session times fixed in timebase.py, schedule in cron)
crontab ~/.hermes/scripts/trade-core/jobs/crontab.txt

# 3-loop acceptance run (requires OpenD SIM)
~/.hermes/scripts/trade-core/jobs/acceptance_run.sh
```

## Legacy catalog (read-only source of parts)

`~/.hermes/scripts/trading/`

## Next step

Execute **WP9** in `docs/03-implementation-playbook.md` (運用・保守 API).
WP0-WP8 are complete.
