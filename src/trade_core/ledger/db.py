"""SQLite connection management and migration runner.

RM-04 (EXTRACT) from legacy ``journal/db.py``.  Only the connection conventions
and migration runner are ported.  The schema is entirely new (Intent-centric,
defined in ``migrations/001_initial.sql``).

Connection conventions:
    - WAL mode, busy_timeout 5000ms, foreign_keys ON, synchronous NORMAL
    - Schema managed via migrations/NNN_*.sql and schema_version table
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from trade_core.config import DEFAULT_DB_PATH

_MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
_MIGRATION_RE = re.compile(r"^(\d{3})_.*\.sql$")


def get_connection(db_path: Path | str | None = None) -> sqlite3.Connection:
    """Open a connection with standard PRAGMAs and all migrations applied.

    Parameters
    ----------
    db_path:
        Path to the SQLite file.  Defaults to the configured ledger path
        (``config/default.yaml`` -> ``ledger.db_path``).  Use ``":memory:"``
        for in-memory databases (testing).
    """
    path = str(db_path) if db_path else str(DEFAULT_DB_PATH)
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA synchronous = NORMAL")

    _apply_migrations(conn)
    return conn


def _applied_version(conn: sqlite3.Connection) -> int:
    """Return the highest applied migration version (0 if fresh DB)."""
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_version'"
    ).fetchone()
    if row is None:
        return 0
    result = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
    return result[0] or 0


def _migration_files() -> list[tuple[int, Path]]:
    """Discover migration SQL files sorted by version number."""
    files: list[tuple[int, Path]] = []
    for path in sorted(_MIGRATIONS_DIR.glob("*.sql")):
        match = _MIGRATION_RE.match(path.name)
        if match:
            files.append((int(match.group(1)), path))
    return files


def _split_statements(sql: str) -> list[str]:
    """Split SQL text into individual statements using sqlite3 parser."""
    statements: list[str] = []
    buffer = ""
    for line in sql.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            stmt = buffer.strip()
            if stmt:
                statements.append(stmt)
            buffer = ""
    stmt = buffer.strip()
    if stmt:
        statements.append(stmt)
    return statements


def _apply_migrations(conn: sqlite3.Connection) -> None:
    """Apply pending migrations in order.  Idempotent and transactional."""
    current = _applied_version(conn)
    for version, path in _migration_files():
        if version <= current:
            continue
        sql = path.read_text(encoding="utf-8")
        try:
            conn.execute("BEGIN")
            for stmt in _split_statements(sql):
                conn.execute(stmt)
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
