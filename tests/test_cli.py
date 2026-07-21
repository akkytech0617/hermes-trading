"""CLI エントリポイント（cli.py）のテスト。"""

from __future__ import annotations

import json

import pytest

from trade_core.cli import main


def test_main_no_args_returns_1(capsys):
    """引数なし → 終了コード 1、stderr にヘルプが出力される。"""
    rc = main([])
    assert rc == 1
    captured = capsys.readouterr()
    assert "usage:" in captured.err


def test_main_version_flag(capsys):
    """--version → 終了コード 0、バージョン文字列が出力される。"""
    rc = main(["--version"])
    assert rc == 0
    captured = capsys.readouterr()
    assert "0.1.0" in captured.out


def test_main_status_command(capsys):
    """status サブコマンド → 終了コード 0、有効な JSON が出力される。"""
    rc = main(["status"])
    assert rc == 0
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["version"] == "0.1.0"
    assert "paused" not in data


def test_main_ledger_without_subcommand(capsys):
    """ledger サブコマンドなし → 終了コード 1（func が未設定）。"""
    rc = main(["ledger"])
    assert rc == 1


def test_main_unknown_command(capsys):
    """不明なコマンド → argparse から SystemExit(2) が発生する。"""
    with pytest.raises(SystemExit) as exc_info:
        main(["nonexistent"])
    assert exc_info.value.code == 2


@pytest.mark.parametrize("command", [["pause"], ["resume"], ["runtime", "once"]])
def test_removed_runtime_commands_are_rejected(command):
    with pytest.raises(SystemExit) as exc_info:
        main(command)
    assert exc_info.value.code == 2


# ── context / observation / intents テスト ────────────────────────────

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


def test_context_research_auto_outside_session(monkeypatch, tmp_db, capsys):
    """AUTO でセッション外の場合 → 終了コード 1。"""
    import trade_core.util.timebase as tb

    monkeypatch.setattr(tb, "current_trade_date", lambda now=None: None)
    rc = main(["context", "research", "--trade-date", "AUTO"])
    assert rc == 1
    captured = capsys.readouterr()
    assert "AUTO" in captured.err or "session" in captured.err


def test_context_research_explicit_date(tmp_db, capsys):
    """明示的日付で context research → 終了コード 0、有効な JSON。"""
    rc = main(["context", "research", "--trade-date", TRADE_DATE])
    assert rc == 0
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["trade_date"] == TRADE_DATE
    assert "market_status" in data
    assert "universe" in data
    assert "recent_observations" in data
    assert "market_flags" in data


def test_context_policy_explicit_date(tmp_db, capsys):
    """明示的日付で context policy → 終了コード 0、有効な JSON。"""
    rc = main(["context", "policy", "--trade-date", TRADE_DATE])
    assert rc == 0
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["trade_date"] == TRADE_DATE
    assert "active_policies" in data
    assert "positions" in data
    assert "account" in data
    assert "open_slots" in data
    assert "risk" in data


def test_observation_write_valid(tmp_db, tmp_path, capsys):
    """有効な observation を書き込み → 終了コード 0、DB に保存される。"""
    obs = {
        "schema_version": 1,
        "source_run_id": "test-run-1",
        "market": {"status": "RTH"},
        "symbols": [{"symbol": "US.AAPL"}, {"symbol": "US.MSFT"}],
    }
    obs_file = tmp_path / "obs.json"
    obs_file.write_text(json.dumps(obs))

    rc = main(
        ["observation", "write", "--file", str(obs_file), "--trade-date", TRADE_DATE]
    )
    assert rc == 0
    captured = capsys.readouterr()
    result = json.loads(captured.out)
    assert "observation_id" in result

    # DB に保存されたことを確認
    repo, conn = _open_repo(tmp_db)
    try:
        rows = repo.list_observations(TRADE_DATE)
        assert len(rows) == 1
        payload = json.loads(rows[0]["payload_json"])
        assert payload["source_run_id"] == "test-run-1"
    finally:
        conn.close()


def test_observation_write_invalid(tmp_db, tmp_path, capsys):
    """無効な observation（必須フィールド欠落）→ 終了コード 1。"""
    obs = {"schema_version": 1, "source_run_id": "test-run-1"}  # market, symbols 欠落
    obs_file = tmp_path / "obs_invalid.json"
    obs_file.write_text(json.dumps(obs))

    rc = main(
        ["observation", "write", "--file", str(obs_file), "--trade-date", TRADE_DATE]
    )
    assert rc == 1
    captured = capsys.readouterr()
    err = json.loads(captured.err)
    assert "error" in err


def test_intents_write_valid(tmp_db, tmp_path, capsys):
    """有効な BUY インテントを書き込み → 終了コード 0、DB に保存される。"""
    repo, conn = _open_repo(tmp_db)
    try:
        repo.upsert_universe_symbol("US.AAA")
        repo.upsert_policy("p1", 1, "active", capital_share=1.0)
    finally:
        conn.close()

    payload = {
        "schema_version": 1,
        "source_run_id": "test-run-1",
        "intents": [
            {
                "symbol": "US.AAA",
                "side": "BUY",
                "qty": 1,
                "limit_price": 100.0,
                "order_style": "LIMIT",
                "reason_code": "test_buy",
                "policy_id": "p1",
            }
        ],
        "holds": [],
    }
    f = tmp_path / "intents.json"
    f.write_text(json.dumps(payload))

    rc = main(["intents", "write", "--file", str(f), "--trade-date", TRADE_DATE])
    assert rc == 0
    captured = capsys.readouterr()
    result = json.loads(captured.out)
    assert result["inserted"] == 1
    assert result["holds"] == 0

    repo, conn = _open_repo(tmp_db)
    try:
        rows = repo.conn.execute(
            "SELECT * FROM intents WHERE trade_date=?", (TRADE_DATE,)
        ).fetchall()
        assert len(rows) == 1
        assert rows[0]["side"] == "BUY"
        assert rows[0]["qty"] == 1
        assert rows[0]["policy_id"] == "p1"
    finally:
        conn.close()


def test_intents_write_invalid_schema(tmp_db, tmp_path, capsys):
    """無効なスキーマ（intents/holds 欠落）→ 終了コード 1、job_runs が failed。"""
    payload = {
        "schema_version": 1,
        "source_run_id": "test-run-1",
        # intents, holds 欠落
    }
    f = tmp_path / "intents_bad.json"
    f.write_text(json.dumps(payload))

    rc = main(["intents", "write", "--file", str(f), "--trade-date", TRADE_DATE])
    assert rc == 1
    captured = capsys.readouterr()
    err = json.loads(captured.err)
    assert "error" in err

    repo, conn = _open_repo(tmp_db)
    try:
        rows = repo.conn.execute(
            "SELECT status FROM job_runs WHERE job_name='policy'"
        ).fetchall()
        assert len(rows) == 1
        assert rows[0]["status"] == "failed"
    finally:
        conn.close()


def test_intents_write_hold_only(tmp_db, tmp_path, capsys):
    """hold のみ（intents 空）→ 終了コード 0、hold_decisions に保存される。"""
    repo, conn = _open_repo(tmp_db)
    try:
        repo.upsert_policy("p1", 1, "active", capital_share=1.0)
    finally:
        conn.close()

    payload = {
        "schema_version": 1,
        "source_run_id": "test-run-1",
        "intents": [],
        "holds": [
            {
                "policy_id": "p1",
                "reason_code": "market_closed",
                "note": "waiting for better entry",
            }
        ],
    }
    f = tmp_path / "holds.json"
    f.write_text(json.dumps(payload))

    rc = main(["intents", "write", "--file", str(f), "--trade-date", TRADE_DATE])
    assert rc == 0
    captured = capsys.readouterr()
    result = json.loads(captured.out)
    assert result["inserted"] == 0
    assert result["holds"] == 1

    repo, conn = _open_repo(tmp_db)
    try:
        rows = repo.conn.execute(
            "SELECT * FROM hold_decisions WHERE trade_date=?", (TRADE_DATE,)
        ).fetchall()
        assert len(rows) == 1
        assert rows[0]["reason_code"] == "market_closed"
        assert rows[0]["policy_id"] == "p1"
    finally:
        conn.close()


def test_intents_write_buy_clamped(tmp_db, tmp_path, capsys):
    """account_snapshot ありで超大 BUY → クランプされる。"""
    repo, conn = _open_repo(tmp_db)
    try:
        repo.upsert_universe_symbol("US.AAA")
        repo.upsert_policy("p1", 1, "active", capital_share=1.0)
        repo.set_runtime_state(
            "account_snapshot",
            json.dumps(
                {
                    "cash": 10000.0,
                    "portfolio_value": 10000.0,
                    "ts": "2026-07-21T22:00:00+09:00",
                }
            ),
        )
    finally:
        conn.close()

    payload = {
        "schema_version": 1,
        "source_run_id": "test-run-1",
        "intents": [
            {
                "symbol": "US.AAA",
                "side": "BUY",
                "qty": 1000,
                "limit_price": 100.0,
                "order_style": "LIMIT",
                "reason_code": "test_buy_large",
                "policy_id": "p1",
            }
        ],
        "holds": [],
    }
    f = tmp_path / "buy_clamp.json"
    f.write_text(json.dumps(payload))

    rc = main(["intents", "write", "--file", str(f), "--trade-date", TRADE_DATE])
    assert rc == 0
    captured = capsys.readouterr()
    result = json.loads(captured.out)
    assert result["inserted"] == 1
    assert result["clamped"] == 1

    repo, conn = _open_repo(tmp_db)
    try:
        row = repo.conn.execute(
            "SELECT qty FROM intents WHERE trade_date=?", (TRADE_DATE,)
        ).fetchone()
        # max_qty = min(floor(10000*0.05/(100*0.10)), floor(10000*1.0/100))
        #         = min(50, 100) = 50
        assert row["qty"] == 50
    finally:
        conn.close()


def test_intents_write_buy_no_snapshot_fail_open(tmp_db, tmp_path, capsys):
    """account_snapshot なしで超大 BUY → fail-open でクランプなし。"""
    repo, conn = _open_repo(tmp_db)
    try:
        repo.upsert_universe_symbol("US.AAA")
        repo.upsert_policy("p1", 1, "active", capital_share=1.0)
        # account_snapshot を設定しない
    finally:
        conn.close()

    payload = {
        "schema_version": 1,
        "source_run_id": "test-run-1",
        "intents": [
            {
                "symbol": "US.AAA",
                "side": "BUY",
                "qty": 1000,
                "limit_price": 100.0,
                "order_style": "LIMIT",
                "reason_code": "test_buy_large",
                "policy_id": "p1",
            }
        ],
        "holds": [],
    }
    f = tmp_path / "buy_noclamp.json"
    f.write_text(json.dumps(payload))

    rc = main(["intents", "write", "--file", str(f), "--trade-date", TRADE_DATE])
    assert rc == 0
    captured = capsys.readouterr()
    result = json.loads(captured.out)
    assert result["inserted"] == 1
    assert result["clamped"] == 0  # クランプなし

    repo, conn = _open_repo(tmp_db)
    try:
        row = repo.conn.execute(
            "SELECT qty FROM intents WHERE trade_date=?", (TRADE_DATE,)
        ).fetchone()
        assert row["qty"] == 1000  # 元の数量のまま
    finally:
        conn.close()
