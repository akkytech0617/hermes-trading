"""WP5 Runtime の FakeBroker 垂直スライステスト。"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path

import pytest

from trade_core.broker import FakeBroker
from trade_core.ledger.db import get_connection
from trade_core.ledger.repository import LedgerRepository
from trade_core.runtime import RuntimeSettings, TradingRuntime
from trade_core.util.timebase import JST, now_jst

TRADE_DATE = "2026-07-21"


@pytest.fixture
def repo() -> LedgerRepository:
    return LedgerRepository(get_connection(":memory:"))


def _runtime(
    repo: LedgerRepository,
    broker: FakeBroker,
    **settings: object,
) -> TradingRuntime:
    return TradingRuntime(
        repo,
        broker,
        RuntimeSettings(**settings),
        clock=now_jst,
    )


def test_r1_pending_buy_fills_and_opens_position(repo: LedgerRepository):
    repo.insert_intent(
        "buy-1",
        TRADE_DATE,
        "US.AAA",
        "BUY",
        2,
        limit_price=100.0,
        policy_id="p1",
        policy_version=1,
    )
    broker = FakeBroker(last_prices={"US.AAA": 100.0}, initial_cash=10_000)

    result = _runtime(repo, broker).run_cycle(TRADE_DATE)

    assert result.drain.submitted == 1
    assert result.poll.filled == 1
    position = repo.get_open_positions()[0]
    assert position["qty"] == 2
    assert position["policy_id"] == "p1"
    assert position["policy_version"] == 1


def test_r2_sell_flattens_position(repo: LedgerRepository):
    repo.apply_fill_to_position("US.AAA", "BUY", 2, 100.0, "p1", 1)
    repo.insert_intent(
        "sell-1",
        TRADE_DATE,
        "US.AAA",
        "SELL",
        2,
        priority=2,
        order_style="MARKETISH",
        policy_id="p1",
        policy_version=1,
    )
    broker = FakeBroker(
        last_prices={"US.AAA": 105.0},
        initial_positions={"US.AAA": (2, 100.0)},
    )

    _runtime(repo, broker).run_cycle(TRADE_DATE)

    assert repo.get_open_positions() == []
    status = repo.conn.execute(
        "SELECT status FROM intents WHERE intent_id='sell-1'"
    ).fetchone()["status"]
    assert status == "filled"


def test_r3_drawdown_enqueues_forced_sell_first(repo: LedgerRepository):
    repo.apply_fill_to_position("US.AAA", "BUY", 2, 100.0, "p1", 1)
    repo.insert_intent(
        "buy-normal",
        TRADE_DATE,
        "US.BBB",
        "BUY",
        1,
        limit_price=50.0,
        policy_id="p2",
        policy_version=1,
    )
    broker = FakeBroker(
        last_prices={"US.AAA": 90.0, "US.BBB": 50.0},
        initial_cash=10_000,
        initial_positions={"US.AAA": (2, 100.0)},
    )

    result = _runtime(repo, broker).run_cycle(TRADE_DATE)

    assert result.forced_sells == 1
    first = repo.conn.execute(
        """SELECT i.reason_code FROM orders o
           JOIN intents i ON i.intent_id=o.intent_id ORDER BY o.id LIMIT 1"""
    ).fetchone()
    assert first["reason_code"] == "forced_drawdown"
    assert all(
        row["status"] == "filled"
        for row in repo.conn.execute("SELECT status FROM intents")
    )


def test_r4_buy_clamped_at_execution_boundary(repo: LedgerRepository):
    repo.insert_intent(
        "buy-large",
        TRADE_DATE,
        "US.AAA",
        "BUY",
        1_000,
        limit_price=100.0,
        policy_id="p1",
        policy_version=1,
    )
    broker = FakeBroker(last_prices={"US.AAA": 100.0}, initial_cash=100_000)

    _runtime(repo, broker).run_cycle(TRADE_DATE)

    intent = repo.conn.execute(
        "SELECT qty, result_note FROM intents WHERE intent_id='buy-large'"
    ).fetchone()
    assert intent["qty"] == 500
    assert "clamped from 1000 to 500" in intent["result_note"]
    assert repo.get_open_positions()[0]["qty"] == 500


def test_r5_fourth_position_is_rejected(repo: LedgerRepository):
    prices: dict[str, float] = {"US.NEW": 25.0}
    positions: dict[str, tuple[int, float]] = {}
    for symbol, policy in (("US.A", "p1"), ("US.B", "p2"), ("US.C", "p3")):
        repo.apply_fill_to_position(symbol, "BUY", 1, 100.0, policy, 1)
        prices[symbol] = 100.0
        positions[symbol] = (1, 100.0)
    repo.insert_intent(
        "buy-fourth",
        TRADE_DATE,
        "US.NEW",
        "BUY",
        1,
        limit_price=25.0,
        policy_id="p4",
        policy_version=1,
    )
    broker = FakeBroker(prices, 10_000, positions)

    _runtime(repo, broker).run_cycle(TRADE_DATE)

    row = repo.conn.execute(
        "SELECT status, result_note FROM intents WHERE intent_id='buy-fourth'"
    ).fetchone()
    assert row["status"] == "rejected"
    assert "max_positions" in row["result_note"]


def test_r6_invalid_quote_flags_without_forced_sell(repo: LedgerRepository):
    repo.apply_fill_to_position("US.AAA", "BUY", 1, 100.0, "p1", 1)
    broker = FakeBroker(
        last_prices={"US.AAA": 0.0},
        initial_positions={"US.AAA": (1, 100.0)},
    )

    result = _runtime(repo, broker).run_cycle(TRADE_DATE)

    assert result.forced_sells == 0
    assert (
        repo.conn.execute(
            "SELECT COUNT(*) FROM market_flags WHERE kind='snapshot_bad'"
        ).fetchone()[0]
        == 1
    )
    assert repo.conn.execute("SELECT COUNT(*) FROM intents").fetchone()[0] == 0


def test_r7_stale_pending_intent_expires(repo: LedgerRepository):
    repo.insert_intent(
        "stale",
        TRADE_DATE,
        "US.AAA",
        "BUY",
        1,
        limit_price=100.0,
    )
    repo.conn.execute(
        "UPDATE intents SET ts='2000-01-01T00:00:00+09:00' WHERE intent_id='stale'"
    )
    broker = FakeBroker(last_prices={"US.AAA": 100.0}, initial_cash=10_000)

    _runtime(repo, broker).run_cycle(TRADE_DATE)

    row = repo.conn.execute(
        "SELECT status, result_note FROM intents WHERE intent_id='stale'"
    ).fetchone()
    assert row["status"] == "expired"
    assert "stale" in row["result_note"]


def test_r8_reconcile_drift_gates_buy(repo: LedgerRepository):
    repo.insert_intent(
        "buy-drifted",
        TRADE_DATE,
        "US.AAA",
        "BUY",
        1,
        limit_price=100.0,
    )
    broker = FakeBroker(
        last_prices={"US.AAA": 100.0},
        initial_cash=10_000,
        initial_positions={"US.AAA": (2, 90.0)},
    )

    result = _runtime(repo, broker).run_cycle(TRADE_DATE)

    assert result.drift_symbols == frozenset({"US.AAA"})
    row = repo.conn.execute(
        "SELECT status, result_note FROM intents WHERE intent_id='buy-drifted'"
    ).fetchone()
    assert row["status"] == "pending"
    assert "reconcile drift" in row["result_note"]


def test_r9_submitted_order_fills_in_later_cycle(repo: LedgerRepository):
    repo.insert_intent(
        "buy-later",
        TRADE_DATE,
        "US.AAA",
        "BUY",
        1,
        limit_price=99.0,
    )
    broker = FakeBroker(last_prices={"US.AAA": 100.0}, initial_cash=10_000)
    runtime = _runtime(repo, broker)

    first = runtime.run_cycle(TRADE_DATE)
    broker.set_last_price("US.AAA", 99.0)
    second = runtime.run_cycle(TRADE_DATE)

    assert first.poll.filled == 0
    assert second.poll.filled == 1
    assert repo.get_open_positions()[0]["qty"] == 1


def test_r10_policy_owner_mismatch_rejected(repo: LedgerRepository):
    repo.apply_fill_to_position("US.AAA", "BUY", 1, 100.0, "p1", 1)
    repo.insert_intent(
        "buy-other-policy",
        TRADE_DATE,
        "US.AAA",
        "BUY",
        1,
        limit_price=100.0,
        policy_id="p2",
        policy_version=1,
    )
    broker = FakeBroker(
        last_prices={"US.AAA": 100.0},
        initial_cash=10_000,
        initial_positions={"US.AAA": (1, 100.0)},
    )

    _runtime(repo, broker).run_cycle(TRADE_DATE)

    row = repo.conn.execute(
        "SELECT status, result_note FROM intents WHERE intent_id='buy-other-policy'"
    ).fetchone()
    assert row["status"] == "rejected"
    assert "p1@1" in row["result_note"]


def test_r11_heartbeat_and_market_snapshot_are_separate(repo: LedgerRepository):
    repo.upsert_universe_symbol("US.AAA")
    broker = FakeBroker(last_prices={"US.AAA": 100.0})

    result = _runtime(repo, broker).run_cycle(TRADE_DATE)

    heartbeat = json.loads(repo.get_runtime_state("last_heartbeat") or "{}")
    assert heartbeat["cycle_id"] == result.cycle_id
    assert heartbeat["status"] == "completed"
    assert repo.conn.execute("SELECT COUNT(*) FROM market_snapshots").fetchone()[0] == 1
    assert repo.conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == 0


def test_r12_stop_request_finishes_active_cycle(repo: LedgerRepository):
    started = threading.Event()
    release = threading.Event()

    class BlockingBroker(FakeBroker):
        def positions(self):
            started.set()
            release.wait(timeout=2)
            return super().positions()

    broker = BlockingBroker()
    runtime = TradingRuntime(
        repo,
        broker,
        RuntimeSettings(cycle_sec=0.01),
        clock=lambda: datetime(2026, 7, 21, 22, tzinfo=JST),
    )

    def stop_after_cycle_starts():
        assert started.wait(timeout=1)
        runtime.request_stop()
        release.set()

    controller = threading.Thread(target=stop_after_cycle_starts)
    controller.start()
    runtime.run_forever()
    controller.join(timeout=1)

    assert not controller.is_alive()
    heartbeat = json.loads(repo.get_runtime_state("last_heartbeat") or "{}")
    assert heartbeat["status"] in {"completed", "session_closed"}


def test_r13_runtime_imports_no_llm_modules():
    runtime_dir = Path(__file__).resolve().parents[1] / "src" / "trade_core" / "runtime"
    forbidden = ("openai", "anthropic", "litellm", "langchain")
    for path in runtime_dir.glob("*.py"):
        source = path.read_text(encoding="utf-8").lower()
        assert all(name not in source for name in forbidden), path


def test_r14_account_snapshot_is_written(repo: LedgerRepository):
    broker = FakeBroker(last_prices={}, initial_cash=10_000)
    broker.set_last_price("US.AAPL", 150.0)

    result = _runtime(repo, broker).run_cycle(TRADE_DATE)

    snapshot = json.loads(repo.get_runtime_state("account_snapshot") or "{}")
    assert snapshot["cycle_id"] == result.cycle_id
    assert isinstance(snapshot["cash"], float)
    assert snapshot["cash"] > 0
    assert isinstance(snapshot["portfolio_value"], float)
    assert snapshot["portfolio_value"] >= snapshot["cash"]
    assert snapshot["portfolio_value"] == snapshot["cash"]
    assert isinstance(snapshot["ts"], str)
