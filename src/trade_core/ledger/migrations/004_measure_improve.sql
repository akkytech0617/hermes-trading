-- WP7: trades（SELL 完了ごとの実現損益）と performance_snapshots
--（Policy/version 別日次集計）、safe/dangerous improvement の rollback 用
-- before/after JSON を追加する。

-- trades: SELL 完了時の実現損益
--   intent_id_open/close の両方を保存し、policy/version 帰属を保持する。
CREATE TABLE trades (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    intent_id_open   TEXT NOT NULL,
    intent_id_close  TEXT NOT NULL,
    symbol           TEXT NOT NULL,
    qty              INTEGER NOT NULL CHECK (typeof(qty)='integer' AND qty > 0),
    entry_px         REAL NOT NULL,
    exit_px          REAL NOT NULL,
    pnl_abs          REAL NOT NULL,
    pnl_pct          REAL NOT NULL,
    holding_seconds  INTEGER NOT NULL CHECK (holding_seconds >= 0),
    exit_reason      TEXT NOT NULL DEFAULT '',
    policy_id        TEXT,
    policy_version   INTEGER,
    trade_date_open  TEXT NOT NULL,
    trade_date_close TEXT NOT NULL,
    closed_at        TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')),
    FOREIGN KEY(intent_id_open)  REFERENCES intents(intent_id),
    FOREIGN KEY(intent_id_close) REFERENCES intents(intent_id)
);
CREATE INDEX idx_trades_symbol_closed ON trades(symbol, closed_at);
CREATE INDEX idx_trades_policy_version_date
    ON trades(policy_id, policy_version, trade_date_close);

-- performance_snapshots: 日次 × Policy/version 別集計
CREATE TABLE performance_snapshots (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date     TEXT NOT NULL,
    policy_id      TEXT,
    policy_version INTEGER,
    realized_pnl   REAL NOT NULL DEFAULT 0,
    trade_count    INTEGER NOT NULL DEFAULT 0,
    win_count      INTEGER NOT NULL DEFAULT 0,
    loss_count     INTEGER NOT NULL DEFAULT 0,
    win_rate       REAL NOT NULL DEFAULT 0,
    notes          TEXT NOT NULL DEFAULT '',
    UNIQUE (trade_date, policy_id, policy_version)
);
CREATE INDEX idx_perf_trade_date ON performance_snapshots(trade_date);

-- improvements に rollback 用 before/after JSON と trade_date を追加する。
-- 既存フィールドは維持する。
ALTER TABLE improvements ADD COLUMN before_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE improvements ADD COLUMN after_json  TEXT NOT NULL DEFAULT '{}';
ALTER TABLE improvements ADD COLUMN trade_date  TEXT NOT NULL DEFAULT '';

INSERT INTO schema_version (version) VALUES (4);
