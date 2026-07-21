# Implementation status

Track work packages from `03-implementation-playbook.md`.

| WP | Title | Status | Notes |
|----|-------|--------|-------|
| 0 | Repo skeleton | DONE | pyproject.toml, package layout, config, tests, docs stubs, hermes venv shared |
| 1 | trade_date / session / config | DONE | timebase.py: current_trade_date, session_window, get_market_status (DST-aware), is_us_equity_session_open, holidays. 27 new tests green |
| 2 | Ledger SQLite | DONE | db.py (WAL+migration runner), 001_initial.sql (13 tables), repository.py (typed CRUD+state machine), 20 tests green |
| 3 | Domain rules | DONE | domain/intent.py (Side/IntentStatus/OrderStyle str-enums, Intent/PortfolioSnapshot dataclasses, priority constants), domain/sizing.py (max_qty_for_buy), domain/safety_rules.py (should_force_close, precheck_intent). repository.py refactored to use domain constants. 37 new tests green |
| 3.5 | WP3 review hardening | DONE | Integer qty (DB CHECK + Python validate), symbol normalization (normalize_symbol/ticker_root), insert_intent pending-fixed, dedup partial unique index, record_fill atomic transaction, update_order_status, get_fill_progress. 206 tests green |
| 4 | Broker port + Fake | DONE | broker/types.py (Quote/PlaceOrderRequest/Result/OrderStatus/BrokerPosition), broker/errors.py (Transient/Fatal hierarchy), broker/port.py (BrokerPort Protocol), broker/fake.py (FakeBroker with limit/touch + MARKETISH + rejects + oversell/cash guards), broker/opend.py (OpenDBroker skeleton calling LEGACY opend-skills subprocess), broker/cli_support.py (run_cli/PYTHON/OPEND_SCRIPTS_DIR). 77 new tests green (B1–B4 + edge cases). 283 total green, 5 live-marker deselected. OQ-3 closed with MINIMUM_INTERPRETATION (config/symbols_blocklist.yaml as authoritative) |
| 5 | Runtime 実行基盤 | DONE | 常駐 Runtime cycle (runtime/loop.py, safety.py, queue_drain.py, reconcile.py, settings.py)、graceful SIGTERM、market_snapshots (migration 002)、reconcile drift BUY gate、BUY clamp at drain (OQ-1 closed)、Policy 帰属、heartbeat、`runtime run` CLI。299 tests green (13 new R-tests), 5 live deselected. OQ-1, OQ-7 closed |
| 6 | Hermes Research/Policy 契約 | DONE | versioned JSON schema (observation.v1.json, intents.v1.json, jsonschema draft-07)、context/write CLI (context research/policy, observation write, intents write)、job_runs (migration 003_jobs.sql, schema_version 3)、BUY clamp 保存時強制 (fail-open when account_snapshot missing)、--trade-date AUTO\|YYYY-MM-DD (error outside core session)、account_snapshot runtime_state 書き込み、jobs/research_prompt.md + jobs/policy_prompt.md、jsonschema>=4,<5 依存追加、TRADE_CORE_DB_PATH env override、research/contract.py + policy/contract.py (WriteResult, write_intents フルパイプライン: semantic checks, BUY clamp, dedup, job_run tracking, 単一トランザクション)。348 tests green, 5 deselected. OQ-1 fully resolved (write-time + drain-time clamp) |
| 7 | Measure/Improve/戦略更新 | NOT_STARTED | trades、performance_snapshots、loop_runs.completed 自動再計算、safe/dangerous improvement |
| 8 | OpenD SIM 3-loop 実証 | NOT_STARTED | OpenD SIM mapping、cron schedule 接続、3 loop 完了・監査 |
| 9 | 運用・保守 API | NOT_STARTED | force-close、approve、rollback、backup/restore、diagnostics、idempotency/audit |

Status values: `NOT_STARTED` | `IN_PROGRESS` | `DONE` | `BLOCKED`

Last updated: 2026-07-21 (WP6 done: 348 tests green, 5 deselected)
