-- WP2: Initial schema for trade-core ledger (Intent-centric, NOT legacy journal)
-- Design source: 02-architecture-decisions-and-detailed-design.md Part C (C3)

CREATE TABLE schema_version (version INTEGER NOT NULL);

-- Active/proposed trading hypotheses
CREATE TABLE policies (
    policy_id      TEXT NOT NULL,
    version        INTEGER NOT NULL,
    status         TEXT NOT NULL DEFAULT 'proposed',  -- proposed|active|paused|rejected
    hypothesis     TEXT NOT NULL DEFAULT '',
    params_json    TEXT NOT NULL DEFAULT '{}',
    capital_share REAL NOT NULL DEFAULT 0.0,
    parent_version INTEGER,
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')),
    updated_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')),
    PRIMARY KEY (policy_id, version)
);

-- Watchlist with active/blocked status
CREATE TABLE universe (
    symbol     TEXT PRIMARY KEY,
    kind       TEXT NOT NULL DEFAULT 'stock',   -- stock|sector_etf
    status     TEXT NOT NULL DEFAULT 'active',  -- active|blocked
    reason     TEXT NOT NULL DEFAULT '',
    added_by   TEXT NOT NULL DEFAULT '',
    protected  INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours'))
);

-- Structured research output per trade_date
CREATE TABLE observations (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')),
    trade_date    TEXT NOT NULL,
    payload_json  TEXT NOT NULL DEFAULT '{}',
    source_run_id TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_observations_trade_date ON observations(trade_date);

-- Price spikes, session_closed, gateway_down, etc.
CREATE TABLE market_flags (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ts           TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')),
    kind         TEXT NOT NULL,              -- price_spike|session_closed|gateway_down|snapshot_bad...
    symbol       TEXT,
    severity     TEXT NOT NULL DEFAULT 'info',  -- info|warning|error
    payload_json TEXT NOT NULL DEFAULT '{}'
);

-- Machine-readable buy/sell intent (core entity)
CREATE TABLE intents (
    intent_id      TEXT PRIMARY KEY,
    ts             TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')),
    trade_date     TEXT NOT NULL,
    policy_id      TEXT,
    policy_version INTEGER,
    symbol         TEXT NOT NULL,
    side           TEXT NOT NULL,              -- BUY|SELL
    qty            REAL NOT NULL,
    limit_price    REAL,
    order_style    TEXT NOT NULL DEFAULT 'LIMIT',  -- LIMIT|MARKET|MARKETISH
    reason_code    TEXT NOT NULL DEFAULT '',
    reason_text    TEXT NOT NULL DEFAULT '',
    priority       INTEGER NOT NULL DEFAULT 3, -- 0=forced,1=manual_close,2=sell,3=buy
    status         TEXT NOT NULL DEFAULT 'pending',  -- pending|submitted|filled|rejected|cancelled|expired
    broker_order_id TEXT,
    result_note    TEXT,
    updated_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours'))
);
CREATE INDEX idx_intents_status_priority_ts ON intents(status, priority, ts);
CREATE INDEX idx_intents_symbol_status ON intents(symbol, status);

-- Explicit HOLD/Skip records
CREATE TABLE hold_decisions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ts           TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')),
    trade_date   TEXT NOT NULL,
    policy_id    TEXT,
    reason_code  TEXT NOT NULL DEFAULT '',
    context_json TEXT NOT NULL DEFAULT '{}'
);

-- Broker order tracking
CREATE TABLE orders (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    intent_id       TEXT NOT NULL REFERENCES intents(intent_id),
    broker_order_id TEXT,
    symbol          TEXT NOT NULL,
    side            TEXT NOT NULL,
    qty             REAL NOT NULL,
    px              REAL,
    status          TEXT NOT NULL DEFAULT 'submitted',
    ts              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours'))
);

-- Fill events linked to orders
CREATE TABLE fills (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(id),
    qty      REAL NOT NULL,
    px       REAL NOT NULL,
    ts       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours'))
);

-- Open positions with avg_cost (real table, updated by apply_fill_to_position)
CREATE TABLE positions (
    symbol     TEXT PRIMARY KEY,
    qty        REAL NOT NULL DEFAULT 0,
    avg_cost   REAL NOT NULL DEFAULT 0,
    opened_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')),
    policy_id  TEXT,
    status     TEXT NOT NULL DEFAULT 'open'  -- open|closed
);

-- Versioned policy/universe/param changes
CREATE TABLE improvements (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ts           TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')),
    analysis     TEXT NOT NULL DEFAULT '',
    changes_json TEXT NOT NULL DEFAULT '{}',
    change_class TEXT NOT NULL DEFAULT 'safe',  -- safe|dangerous
    apply_status TEXT NOT NULL DEFAULT 'pending',  -- pending|applied|awaiting_human|rolled_back
    rollback_ref TEXT,
    no_change    INTEGER NOT NULL DEFAULT 0
);

-- Phase-1 loop completion tracking
CREATE TABLE loop_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date  TEXT NOT NULL,
    research_ok INTEGER NOT NULL DEFAULT 0,
    decide_ok   INTEGER NOT NULL DEFAULT 0,
    act_ok      INTEGER NOT NULL DEFAULT 0,
    measure_ok  INTEGER NOT NULL DEFAULT 0,
    improve_ok  INTEGER NOT NULL DEFAULT 0,
    completed   INTEGER NOT NULL DEFAULT 0,
    notes       TEXT NOT NULL DEFAULT ''
);

-- Runtime state (paused, consecutive_no_change, last_heartbeat, etc.)
CREATE TABLE runtime_state (
    key        TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);

-- Record migration version
INSERT INTO schema_version (version) VALUES (1);
