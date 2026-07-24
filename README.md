# trade-core

Autonomous SIMULATE trading core for Hermes Agent.

**Status:** WP8.5 complete (無人ループ完成・docs整理). 441 tests green, 11 live-marker deselected. 次: `jobs/cutover_prompt.md` で稼働切替 → フェーズ1合格判定 → WP9.

## Design docs (start here)

See [`docs/README.md`](docs/README.md) for the full reading order.

Key living docs:

1. [`docs/DATA_CONTRACT.md`](docs/DATA_CONTRACT.md) — data contract, schemas, JSON specs (authoritative)
2. [`docs/RUNBOOK.md`](docs/RUNBOOK.md) — operations, CLI reference, troubleshooting
3. [`docs/03-implementation-playbook.md`](docs/03-implementation-playbook.md) — WP8.5 (done) + WP9 (not started)
4. [`docs/04-reuse-migration-playbook.md`](docs/04-reuse-migration-playbook.md) — un-executed migration recipes (RM-05/10/13/14)

Design history (frozen, reference only): [`docs/history/`](docs/history/)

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
  jobs/                   # opend-start.sh, opend-stop.sh, job prompts, crontab
  tests/                  # pytest test suite
  docs/                   # living docs (DATA_CONTRACT, RUNBOOK, playbooks, ...)
    history/              # frozen design history (00-04, background, review_comment)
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

## CLI Commands (overview)

| Group | Commands | Description |
|-------|----------|-------------|
| Runtime | `runtime run`, `status`, `--version` | 常駐 loop（cron が開始・停止）、システム状態 |
| Research/Policy | `context research/policy`, `observation write`, `intents write` | Hermes job 契約 CLI（Ledger のみ読み書き） |
| Measure/Improve | `measure run`, `improve propose/apply/rollback` | 成績集計・戦略更新（safe 自動適用、dangerous は awaiting_human） |
| Reconcile | `reconcile check` | Broker vs Ledger positions pre-flight check |
| Ops lifecycle | `runtime-start.sh`, `runtime-stop.sh`, `opend-start.sh`, `opend-stop.sh` | cron / 手動起動停止（`jobs/` 配下） |

Full usage, examples, and SQLite verification queries: see [`docs/RUNBOOK.md`](docs/RUNBOOK.md).

## Legacy catalog (read-only source of parts)

`~/.hermes/scripts/trading/`

## Next step

Execute **稼働切替** — see [`jobs/cutover_prompt.md`](jobs/cutover_prompt.md) (Hermes 対話セッションで実行). WP8.5 完了後、3 ループ完走でフェーズ1合格.
WP0–WP8 are complete.
