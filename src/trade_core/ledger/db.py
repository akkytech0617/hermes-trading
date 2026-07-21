"""SQLite 接続管理とマイグレーション実行器。

RM-04 (EXTRACT) は旧 ``journal/db.py`` からの抽出。接続規約とマイグレーション実行器のみを移植した。
スキーマは完全に新規で、インテントを中心に ``migrations/001_initial.sql`` で定義されている。

接続規約:
    - WAL モード、busy_timeout 5000ms、foreign_keys ON、synchronous NORMAL
    - スキーマは migrations/NNN_*.sql と schema_version テーブルで管理
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from trade_core.config import DEFAULT_DB_PATH

_MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
_MIGRATION_RE = re.compile(r"^(\d{3})_.*\.sql$")


def get_connection(db_path: Path | str | None = None) -> sqlite3.Connection:
    """標準 PRAGMA を設定し、全マイグレーションを適用した接続を開く。

    Parameters
    ----------
    db_path:
        SQLite ファイルのパス。指定がない場合は設定された ledger パス
        （``config/default.yaml`` -> ``ledger.db_path``）を使用する。
        インメモリデータベース（テスト用）には ``":memory:"`` を指定する。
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
    """適用済みマイグレーションの最大バージョンを返す（新規 DB は 0）。"""
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_version'"
    ).fetchone()
    if row is None:
        return 0
    result = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
    return result[0] or 0


def _migration_files() -> list[tuple[int, Path]]:
    """バージョン番号順にソートされたマイグレーション SQL ファイルを取得する。"""
    files: list[tuple[int, Path]] = []
    for path in sorted(_MIGRATIONS_DIR.glob("*.sql")):
        match = _MIGRATION_RE.match(path.name)
        if match:
            files.append((int(match.group(1)), path))
    return files


def _split_statements(sql: str) -> list[str]:
    """sqlite3 パーサーを使って SQL テキストを個別の文に分割する。"""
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
    """保留中のマイグレーションを順に適用する。冪等かつトランザクション制御する。"""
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
