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
| 5 | Runtime vertical slice | NOT_STARTED | Milestone |
| 6 | AI contracts (context/write) | NOT_STARTED | |
| 7 | Measure / improve / human | NOT_STARTED | Phase-1 loops |
| 8 | Live SIM optional | NOT_STARTED | |

Status values: `NOT_STARTED` | `IN_PROGRESS` | `DONE` | `BLOCKED`

Last updated: 2026-07-21 (WP4 done)
