# trade-core

Autonomous SIMULATE trading core for Hermes Agent.

**Status:** WP0 complete (repo skeleton + environment). Implementation WP1+ pending.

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

See [`docs/RUNBOOK.md`](docs/RUNBOOK.md) for full setup and operational details.

## Legacy catalog (read-only source of parts)

`~/.hermes/scripts/trading/`

## Next step

Execute **WP0** in `docs/03-implementation-playbook.md`, using `docs/04-reuse-migration-playbook.md` for any legacy port.
