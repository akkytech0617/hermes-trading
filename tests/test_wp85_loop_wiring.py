"""WP8.5-A: ループ完走配線と祝日 idle の単体テスト。"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from trade_core.broker.fake import FakeBroker
from trade_core.cli import main
from trade_core.improve.contract import apply_improvement, propose_improvement
from trade_core.ledger.db import get_connection
from trade_core.ledger.repository import LedgerRepository
from trade_core.policy.contract import write_intents
from trade_core.runtime import RuntimeSettings, TradingRuntime
from trade_core.util.timebase import JST

TRADE_DATE = "2026-07-22"


@pytest.fixture
def tmp_db(monkeypatch, tmp_path):
    """TRADE_CORE_DB_PATH を一時ファイルに設定し、初期化済み DB を準備する。"""
    db_path = str(tmp_path / "wp85.sqlite3")
    monkeypatch.setenv("TRADE_CORE_DB_PATH", db_path)

    from trade_core.ledger.db import get_connection

    conn = get_connection(db_path)
    conn.close()
    return db_path


def _open_repo(db_path: str) -> tuple[LedgerRepository, Any]:
    from trade_core.ledger.db import get_connection

    conn = get_connection(db_path)
    return LedgerRepository(conn), conn


@pytest.fixture
def repo() -> LedgerRepository:
    return LedgerRepository(get_connection(":memory:"))


def _make_settings() -> RuntimeSettings:
    return RuntimeSettings(
        env="SIMULATE",
        cycle_sec=120.0,
        stale_intent_sec=10**9,
        max_positions=3,
        one_trade_cap=0.05,
        forced_dd_pct=-10.0,
        blocklist=frozenset(),
    )


def _make_account(cash: float = 100_000.0) -> dict[str, object]:
    return {"cash": cash, "portfolio_value": cash}


def _write_json(tmp_path: Path, name: str, data: dict[str, Any]) -> Path:
    f = tmp_path / name
    f.write_text(json.dumps(data))
    return f


# ── research_ok 配線 ─────────────────────────────────────────────────


def test_wp85_observation_write_cli_sets_research_ok(tmp_db, tmp_path, capsys):
    """observation write CLI 成功で research_ok=1 になる。"""
    obs = {
        "schema_version": 1,
        "source_run_id": "test-run-1",
        "market": {"status": "RTH"},
        "symbols": [{"symbol": "US.AAA"}],
    }
    obs_file = _write_json(tmp_path, "obs.json", obs)

    rc = main(
        ["observation", "write", "--file", str(obs_file), "--trade-date", TRADE_DATE]
    )
    assert rc == 0

    repo, conn = _open_repo(tmp_db)
    try:
        run = repo.get_loop_run(TRADE_DATE)
        assert run is not None
        assert run["research_ok"] == 1
    finally:
        conn.close()


# ── decide_ok 配線 ───────────────────────────────────────────────────


def test_wp85_decide_ok_on_intent_insert(repo: LedgerRepository):
    """Intent が 1 件以上 insert されると decide_ok=1 になる。"""
    repo.upsert_policy("P1", version=1, status="active", capital_share=1.0)
    repo.upsert_universe_symbol("US.AAA", status="active")
    payload = {
        "schema_version": 1,
        "source_run_id": "run-1",
        "intents": [
            {
                "symbol": "US.AAA",
                "side": "BUY",
                "qty": 10,
                "limit_price": 100.0,
                "order_style": "LIMIT",
                "reason_code": "test",
                "policy_id": "P1",
            }
        ],
        "holds": [],
    }
    result = write_intents(
        repo,
        trade_date=TRADE_DATE,
        data=payload,
        settings=_make_settings(),
        account_snapshot=_make_account(),
    )
    assert result.inserted == 1
    run = repo.get_loop_run(TRADE_DATE)
    assert run is not None
    assert run["decide_ok"] == 1


def test_wp85_decide_ok_on_holds_only(repo: LedgerRepository):
    """HOLD だけ記録されても decide_ok=1 になる。"""
    repo.upsert_policy("P1", version=1, status="active", capital_share=1.0)
    payload = {
        "schema_version": 1,
        "source_run_id": "run-1",
        "intents": [],
        "holds": [
            {
                "policy_id": "P1",
                "reason_code": "risk_off",
                "note": "wait for better entry",
            }
        ],
    }
    result = write_intents(
        repo,
        trade_date=TRADE_DATE,
        data=payload,
        settings=_make_settings(),
        account_snapshot=_make_account(),
    )
    assert result.holds == 1
    assert result.inserted == 0
    run = repo.get_loop_run(TRADE_DATE)
    assert run is not None
    assert run["decide_ok"] == 1


def test_wp85_decide_ok_not_set_when_all_skipped_no_holds(repo: LedgerRepository):
    """Intent も HOLD も無ければ decide_ok は 0 のまま。"""
    repo.upsert_policy("P1", version=1, status="active", capital_share=1.0)
    # 無効な symbol で skip させる
    payload = {
        "schema_version": 1,
        "source_run_id": "run-1",
        "intents": [
            {
                "symbol": "INVALID",
                "side": "BUY",
                "qty": 10,
                "limit_price": 100.0,
                "order_style": "LIMIT",
                "reason_code": "test",
                "policy_id": "P1",
            }
        ],
        "holds": [],
    }
    result = write_intents(
        repo,
        trade_date=TRADE_DATE,
        data=payload,
        settings=_make_settings(),
        account_snapshot=_make_account(),
    )
    assert result.inserted == 0
    assert result.holds == 0
    assert len(result.skipped) == 1
    run = repo.get_loop_run(TRADE_DATE)
    # loop_runs 行が無ければ decide_ok は未設定（0 扱い）
    assert run is None or run["decide_ok"] == 0


# ── improve_ok 配線 ───────────────────────────────────────────────────


def test_wp85_improve_ok_on_propose_no_change(repo: LedgerRepository):
    """improve propose no_change で improve_ok=1 になる。"""
    proposal = propose_improvement(repo, trade_date=TRADE_DATE)
    assert proposal is not None
    run = repo.get_loop_run(TRADE_DATE)
    assert run is not None
    assert run["improve_ok"] == 1


def test_wp85_improve_ok_on_apply(repo: LedgerRepository):
    """improve apply 成功で improve_ok=1 になる。"""
    repo.upsert_policy("P1", version=1, status="active", capital_share=1.0)
    proposal = propose_improvement(
        repo,
        trade_date=TRADE_DATE,
        changes={
            "action": "capital_share_bump",
            "policy_id": "P1",
            "new_capital_share": 1.01,
            "new_hypothesis": "bump",
            "delta": 0.01,
        },
    )
    outcome = apply_improvement(repo, proposal.improvement_id)
    assert outcome.status == "applied"
    run = repo.get_loop_run(TRADE_DATE)
    assert run is not None
    assert run["improve_ok"] == 1


# ── 祝日 idle ─────────────────────────────────────────────────────────


def test_wp85_holiday_runtime_idle_no_broker_calls(repo: LedgerRepository):
    """米国休日は session_closed で idle し、broker 呼び出しを行わない。"""

    class CountingBroker(FakeBroker):
        def __init__(self) -> None:
            super().__init__(last_prices={})
            self.calls = 0

        def positions(self):
            self.calls += 1
            return super().positions()

        def quotes(self, symbols):
            self.calls += 1
            return super().quotes(symbols)

        def cash(self):
            self.calls += 1
            return super().cash()

    broker = CountingBroker()
    runtime = TradingRuntime(
        repo=repo,
        broker=broker,
        settings=_make_settings(),
        # 2026-07-03 は Independence Day (observed) 休日
        clock=lambda: datetime(2026, 7, 3, 22, 30, tzinfo=JST),
    )
    result = runtime.run_cycle()
    assert result.status == "session_closed"
    assert result.trade_date == "2026-07-03"
    assert broker.calls == 0
    heartbeat = json.loads(repo.get_runtime_state("last_heartbeat") or "{}")
    assert heartbeat["status"] == "session_closed"
    assert heartbeat["trade_date"] == "2026-07-03"
