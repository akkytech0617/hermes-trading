-- WP5: Runtime execution snapshots and position ownership versioning

CREATE TABLE market_snapshots (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id   TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    symbol     TEXT NOT NULL,
    last       REAL NOT NULL,
    invalid    INTEGER NOT NULL DEFAULT 0 CHECK (invalid IN (0, 1)),
    source     TEXT NOT NULL DEFAULT 'broker',
    ts         TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S+09:00', 'now', '9 hours')),
    UNIQUE (cycle_id, symbol)
);
CREATE INDEX idx_market_snapshots_trade_date_symbol
ON market_snapshots(trade_date, symbol, ts);

ALTER TABLE positions ADD COLUMN policy_version INTEGER;

INSERT INTO schema_version (version) VALUES (2);
