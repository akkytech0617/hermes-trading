-- WP2: trade-core Ledgerの初期スキーマ（旧JournalではなくIntent中心）
-- 設計元: 02-architecture-decisions-and-detailed-design.md Part C（C3）

CREATE TABLE schema_version (version INTEGER NOT NULL);

-- 有効または提案中の取引仮説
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

-- active/blocked状態を持つ監視銘柄
CREATE TABLE universe (
    symbol     TEXT PRIMARY KEY,
    kind       TEXT NOT NULL DEFAULT 'stock',   -- stock|sector_etf
    status     TEXT NOT NULL DEFAULT 'active',  -- active|blocked
    reason     TEXT NOT NULL DEFAULT '',
    added_by   TEXT NOT NULL DEFAULT '',
    protected  INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours'))
);

-- trade_dateごとの構造化された調査結果
CREATE TABLE observations (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')),
    trade_date    TEXT NOT NULL,
    payload_json  TEXT NOT NULL DEFAULT '{}',
    source_run_id TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_observations_trade_date ON observations(trade_date);

-- 価格急変、セッション終了、Gateway停止など
CREATE TABLE market_flags (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ts           TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')),
    kind         TEXT NOT NULL,              -- price_spike|session_closed|gateway_down|snapshot_bad...
    symbol       TEXT,
    severity     TEXT NOT NULL DEFAULT 'info',  -- info|warning|error
    payload_json TEXT NOT NULL DEFAULT '{}'
);

-- 機械可読な売買Intent（中核エンティティ）
CREATE TABLE intents (
    intent_id      TEXT PRIMARY KEY,
    ts             TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')),
    trade_date     TEXT NOT NULL,
    policy_id      TEXT,
    policy_version INTEGER,
    symbol         TEXT NOT NULL,
    side           TEXT NOT NULL,              -- BUY|SELL
    qty            INTEGER NOT NULL CHECK (typeof(qty)='integer' AND qty > 0),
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

-- 重複抑制: 同一 (symbol, side, reason_code, policy_id, trade_date) の
-- active intent（pending/submitted）は1件のみ許可する。
-- policy_id が NULL の場合は '__none__' で代替して比較する（SQLite は
-- UNIQUE 制約で NULL 同士を異なる値として扱うため）。
-- 終端状態（filled/rejected/cancelled/expired）は対象外のため、
-- rejected 後の再投入を許可する。
CREATE UNIQUE INDEX idx_intents_dedup_active
ON intents(
    symbol,
    side,
    reason_code,
    COALESCE(policy_id, '__none__'),
    trade_date
)
WHERE status IN ('pending', 'submitted');

-- 明示的なHOLD/Skip記録
CREATE TABLE hold_decisions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ts           TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')),
    trade_date   TEXT NOT NULL,
    policy_id    TEXT,
    reason_code  TEXT NOT NULL DEFAULT '',
    context_json TEXT NOT NULL DEFAULT '{}'
);

-- Broker注文の追跡
CREATE TABLE orders (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    intent_id       TEXT NOT NULL REFERENCES intents(intent_id),
    broker_order_id TEXT,
    symbol          TEXT NOT NULL,
    side            TEXT NOT NULL,
    qty             INTEGER NOT NULL CHECK (typeof(qty)='integer' AND qty > 0),
    px              REAL,
    status          TEXT NOT NULL DEFAULT 'submitted',
    ts              TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours'))
);

-- 注文に紐づく約定イベント
CREATE TABLE fills (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(id),
    qty      INTEGER NOT NULL CHECK (typeof(qty)='integer' AND qty > 0),
    px       REAL NOT NULL,
    ts       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours'))
);
CREATE INDEX idx_fills_order_id ON fills(order_id);
CREATE INDEX idx_orders_intent_id ON orders(intent_id);

-- 平均取得単価を持つ保有ポジション（apply_fill_to_positionが更新する実テーブル）
CREATE TABLE positions (
    symbol     TEXT PRIMARY KEY,
    qty        INTEGER NOT NULL DEFAULT 0 CHECK (typeof(qty)='integer' AND qty >= 0),
    avg_cost   REAL NOT NULL DEFAULT 0,
    opened_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')),
    policy_id  TEXT,
    status     TEXT NOT NULL DEFAULT 'open'  -- open|closed
);

-- バージョン管理されたPolicy・Universe・パラメーター変更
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

-- フェーズ1のループ完了状況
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

-- Runtime状態（paused、consecutive_no_change、last_heartbeatなど）
CREATE TABLE runtime_state (
    key        TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);

-- Migrationバージョンを記録
INSERT INTO schema_version (version) VALUES (1);
