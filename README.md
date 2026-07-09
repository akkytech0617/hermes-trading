# trade-core

Autonomous SIMULATE trading core for Hermes Agent.

**Status:** repository bootstrap — documentation placed, implementation not started.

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

## Layout

```
trade-core/
  README.md
  docs/           # requirements, design, playbook, status
  config/         # (to be filled in WP0–1)
  src/trade_core/ # (to be filled per playbook)
  jobs/
  tests/
  .state/         # runtime data (gitignored later)
```

## Legacy catalog (read-only source of parts)

`~/.hermes/scripts/trading/`

## Next step

Execute **WP0** in `docs/03-implementation-playbook.md`, using `docs/04-reuse-migration-playbook.md` for any legacy port.
