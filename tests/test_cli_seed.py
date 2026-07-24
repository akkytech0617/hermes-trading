"""WP8.5-B: policy / universe シード CLI のテスト。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from trade_core.cli import main

TRADE_DATE = "2026-07-21"


@pytest.fixture
def tmp_db(monkeypatch, tmp_path):
    """TRADE_CORE_DB_PATH を一時ファイルに設定し、初期化済み DB を準備する。"""
    db_path = str(tmp_path / "test_ledger.sqlite3")
    monkeypatch.setenv("TRADE_CORE_DB_PATH", db_path)

    from trade_core.ledger.db import get_connection

    conn = get_connection(db_path)
    conn.close()
    return db_path


def _open_repo(db_path: str):
    from trade_core.ledger.db import get_connection
    from trade_core.ledger.repository import LedgerRepository

    conn = get_connection(db_path)
    return LedgerRepository(conn), conn


def test_policy_upsert_and_list_roundtrip(tmp_db, capsys):
    """policy upsert → list で反映されること。"""
    rc = main(
        [
            "policy",
            "upsert",
            "--policy-id",
            "p1",
            "--policy-version",
            "1",
            "--status",
            "active",
            "--capital-share",
            "1.0",
            "--hypothesis",
            "test hypothesis",
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["policy_id"] == "p1"
    assert out["version"] == 1
    assert out["status"] == "active"
    assert out["capital_share"] == 1.0

    rc = main(["policy", "list"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    policies = data["policies"]
    assert len(policies) == 1
    assert policies[0]["policy_id"] == "p1"
    assert policies[0]["version"] == 1
    assert policies[0]["status"] == "active"
    assert policies[0]["capital_share"] == 1.0
    assert policies[0]["hypothesis"] == "test hypothesis"


def test_policy_upsert_from_seed_file(tmp_db, capsys, tmp_path):
    """seed file から policy upsert ができること。"""
    seed = {
        "policy_id": "p1",
        "version": 1,
        "status": "active",
        "capital_share": 1.0,
        "hypothesis": "seed hypothesis",
        "params": {"foo": "bar"},
    }
    f = tmp_path / "seed.json"
    f.write_text(json.dumps(seed))

    rc = main(["policy", "upsert", "--file", str(f)])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["policy_id"] == "p1"

    repo, conn = _open_repo(tmp_db)
    try:
        rows = repo.list_policies()
        assert len(rows) == 1
        assert rows[0]["policy_id"] == "p1"
        assert json.loads(rows[0]["params_json"]) == {"foo": "bar"}
    finally:
        conn.close()


def test_policy_upsert_invalid_status(tmp_db, capsys):
    """無効な status は exit 1 する。"""
    rc = main(
        [
            "policy",
            "upsert",
            "--policy-id",
            "p1",
            "--policy-version",
            "1",
            "--status",
            "invalid",
        ]
    )
    assert rc == 1
    err = json.loads(capsys.readouterr().err)
    assert "error" in err
    assert "invalid status" in err["error"]


def test_universe_add_remove_list_roundtrip(tmp_db, capsys):
    """universe add → list → remove → list の一連が動作すること。"""
    rc = main(["universe", "add", "AAPL", "US.MSFT", "XLK"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["added"] == ["US.AAPL", "US.MSFT", "US.XLK"]

    rc = main(["universe", "list"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert len(data["universe"]) == 3
    assert {row["symbol"] for row in data["universe"]} == {
        "US.AAPL",
        "US.MSFT",
        "US.XLK",
    }
    assert all(row["status"] == "active" for row in data["universe"])
    assert all("protected" not in row for row in data["universe"])

    rc = main(["universe", "remove", "AAPL"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["removed"] == "US.AAPL"
    assert out["status"] == "blocked"

    rc = main(["universe", "list"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert len(data["universe"]) == 3
    removed = next(row for row in data["universe"] if row["symbol"] == "US.AAPL")
    assert removed["status"] == "blocked"


def test_universe_add_blocklisted_rejected(tmp_db, capsys):
    """ブロックリスト銘柄は追加時に拒否され exit 1 する。"""
    rc = main(["universe", "add", "SPY"])
    assert rc == 1
    err = json.loads(capsys.readouterr().err)
    assert "error" in err
    assert "blocklist" in err["error"]


def test_universe_add_invalid_status(tmp_db, capsys):
    """無効な universe status は拒否される。"""
    rc = main(["universe", "add", "--status", "invalid", "AAPL"])
    assert rc == 1
    err = json.loads(capsys.readouterr().err)
    assert "error" in err


def test_initial_seed_files_are_valid(monkeypatch, tmp_path):
    """初期シードファイルが読み込み可能で、ブロックリストに含まれないこと。"""
    from trade_core.config import load_blocklist

    blocklist = load_blocklist()

    root = Path(__file__).resolve().parent.parent / "config" / "seed"
    policy_file = root / "initial_policy.json"
    universe_file = root / "initial_universe.json"

    assert policy_file.exists()
    assert universe_file.exists()

    policy = json.loads(policy_file.read_text())
    assert policy["policy_id"] == "p1"
    assert policy["version"] == 1
    assert policy["status"] == "active"
    assert policy["capital_share"] == 1.0
    assert policy["hypothesis"]

    universe = json.loads(universe_file.read_text())
    symbols = universe["symbols"]
    assert len(symbols) == 10
    for entry in symbols:
        assert entry["symbol"]
        assert entry["kind"] in ("stock", "sector_etf")
        assert entry["symbol"] not in blocklist


def test_initial_seed_policy_can_be_upserted(tmp_db, capsys, monkeypatch):
    """本番の initial_policy.json を --file で upsert できること。"""
    root = Path(__file__).resolve().parent.parent / "config" / "seed"
    policy_file = root / "initial_policy.json"

    rc = main(["policy", "upsert", "--file", str(policy_file)])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["policy_id"] == "p1"
    assert out["version"] == 1
    assert out["status"] == "active"
    assert out["capital_share"] == 1.0


def test_initial_seed_universe_symbols_not_blocklisted():
    """initial_universe.json の全シンボルが正規化されブロックリストにないこと。"""
    import json

    from trade_core.config import load_blocklist
    from trade_core.domain import normalize_symbol, ticker_root

    root = Path(__file__).resolve().parent.parent / "config" / "seed"
    universe = json.loads((root / "initial_universe.json").read_text())
    blocklist = load_blocklist()

    for entry in universe["symbols"]:
        sym = normalize_symbol(entry["symbol"])
        assert ticker_root(sym) not in blocklist
