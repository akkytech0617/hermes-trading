"""WP8.5-A: 本番配線のみで loop_runs.completed=1 になる end-to-end テスト。

既存の e2e テストとは異なり、loop_runs の step フラグは一切手動で設定しない。
observation write → intents write → runtime → measure run → improve propose の
本番コード経由で 5 step が揃うことを検証する。
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any

import pytest

from trade_core.broker.fake import FakeBroker
from trade_core.cli import main
from trade_core.config import load_blocklist
from trade_core.ledger.db import get_connection
from trade_core.ledger.repository import LedgerRepository
from trade_core.runtime import RuntimeSettings, TradingRuntime

TRADE_DATE = "2026-07-22"


@pytest.fixture
def tmp_db(monkeypatch, tmp_path):
    """TRADE_CORE_DB_PATH を一時ファイルに向け、cli.main から同じ DB が見えるようにする。"""
    db_path = str(tmp_path / "wp85_e2e.sqlite3")
    monkeypatch.setenv("TRADE_CORE_DB_PATH", db_path)

    conn = get_connection(db_path)
    conn.close()
    return db_path


def _open_repo(db_path: str) -> tuple[LedgerRepository, Any]:
    conn = get_connection(db_path)
    return LedgerRepository(conn), conn


def _fixed_clock(when: datetime.datetime):
    """固定の時刻を返す clock。tz-aware JST を必ず返す。"""

    def _now() -> datetime.datetime:
        if when.tzinfo is None:
            return when.replace(tzinfo=datetime.timezone(datetime.timedelta(hours=9)))
        return when

    return _now


def _write_json(tmp_path: Path, name: str, data: dict[str, Any]) -> Path:
    f = tmp_path / name
    f.write_text(json.dumps(data))
    return f


def test_wp85_e2e_production_loop_reaches_completed(
    tmp_path, tmp_db, monkeypatch, capsys
):
    """本番コード経由で 5 step が揃い、loop_runs.completed=1 になる。"""
    blocklist = load_blocklist()
    settings = RuntimeSettings(
        env="SIMULATE",
        cycle_sec=120.0,
        stale_intent_sec=10**9,
        max_positions=3,
        one_trade_cap=0.05,
        forced_dd_pct=-10.0,
        blocklist=frozenset(blocklist),
    )
    monkeypatch.chdir(tmp_path)

    db_path = tmp_db
    repo, conn = _open_repo(db_path)
    repo.upsert_policy(
        "P1",
        version=1,
        status="active",
        capital_share=1.0,
        hypothesis="e2e",
    )
    repo.upsert_universe_symbol("US.AAA", status="active")
    repo.set_runtime_state(
        "account_snapshot",
        json.dumps(
            {
                "cash": 100_000.0,
                "portfolio_value": 100_000.0,
                "ts": "2026-07-22T13:00:00+09:00",
                "cycle_id": "seed",
            }
        ),
    )

    # step 1: observation write (research contract / CLI) → research_ok
    obs = {
        "schema_version": 1,
        "source_run_id": "e2e-research",
        "market": {"status": "RTH"},
        "symbols": [{"symbol": "US.AAA"}],
    }
    obs_file = _write_json(tmp_path, "obs.json", obs)
    rc = main(
        ["observation", "write", "--file", str(obs_file), "--trade-date", TRADE_DATE]
    )
    assert rc == 0
    capsys.readouterr()  # バッファをクリア

    # step 2: intents write (policy contract / CLI) → decide_ok
    intents = {
        "schema_version": 1,
        "source_run_id": "e2e-policy",
        "intents": [
            {
                "symbol": "US.AAA",
                "side": "BUY",
                "qty": 10,
                "limit_price": 100.0,
                "order_style": "LIMIT",
                "reason_code": "e2e_buy",
                "policy_id": "P1",
            }
        ],
        "holds": [],
    }
    intents_file = _write_json(tmp_path, "intents.json", intents)
    rc = main(
        ["intents", "write", "--file", str(intents_file), "--trade-date", TRADE_DATE]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["inserted"] == 1

    # step 3: runtime cycle で BUY を drain → poll で fill
    broker = FakeBroker(
        last_prices={"US.AAA": 100.0},
        initial_cash=100_000.0,
    )
    runtime = TradingRuntime(
        repo=repo,
        broker=broker,
        settings=settings,
        clock=_fixed_clock(datetime.datetime(2026, 7, 22, 22, 30, 0)),
    )
    cycle1 = runtime.run_cycle(trade_date=TRADE_DATE)
    assert cycle1.status == "completed"
    pos_rows = repo._conn.execute(
        "SELECT symbol, qty, status FROM positions"
    ).fetchall()
    found_buy_fill = any(
        r["symbol"] == "US.AAA" and int(r["qty"]) == 10 and r["status"] == "open"
        for r in pos_rows
    )
    assert found_buy_fill, f"position not opened: {list(pos_rows)}"

    # step 4: measure run → act_ok / measure_ok
    rc = main(["measure", "run", "--trade-date", TRADE_DATE])
    assert rc == 0
    measure_out = json.loads(capsys.readouterr().out)
    assert measure_out["act_ok"] is True
    assert measure_out["measure_ok"] is True

    # step 5: improve propose no_change → improve_ok
    rc = main(["improve", "propose", "--trade-date", TRADE_DATE])
    assert rc == 0
    improve_out = json.loads(capsys.readouterr().out)
    assert "no_change" in improve_out["summary"]

    # 本番配線のみで completed=1
    run = repo.get_loop_run(TRADE_DATE)
    assert run is not None
    assert run["research_ok"] == 1
    assert run["decide_ok"] == 1
    assert run["act_ok"] == 1
    assert run["measure_ok"] == 1
    assert run["improve_ok"] == 1
    assert run["completed"] == 1

    conn.close()
