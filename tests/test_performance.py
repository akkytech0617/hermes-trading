"""WP7 / M2: performance_snapshots 集計テスト。"""

from __future__ import annotations

import pytest

from trade_core.domain.intent import IntentStatus, OrderStyle, Side
from trade_core.ledger.db import get_connection
from trade_core.ledger.repository import LedgerRepository


@pytest.fixture
def repo() -> LedgerRepository:
    conn = get_connection(":memory:")
    return LedgerRepository(conn)


def _seed(repo: LedgerRepository, policy_id: str = "P1") -> None:
    repo.upsert_policy(
        policy_id=policy_id,
        version=1,
        status="active",
        capital_share=1.0,
    )


def _round_trip(
    repo: LedgerRepository,
    *,
    symbol: str,
    entry_px: float,
    exit_px: float,
    policy_id: str = "P1",
    policy_version: int = 1,
    buy_qty: int = 10,
    sell_qty: int = 10,
    trade_date: str = "2026-07-22",
    exit_reason: str = "exit",
) -> None:
    repo.upsert_universe_symbol(symbol, status="active")
    buy_id = f"{symbol}-buy-{entry_px}-{exit_px}"
    sell_id = f"{symbol}-sell-{entry_px}-{exit_px}"
    repo.insert_intent(
        intent_id=buy_id,
        trade_date=trade_date,
        symbol=symbol,
        side=Side.BUY,
        qty=buy_qty,
        priority=3,
        order_style=OrderStyle.LIMIT,
        limit_price=entry_px,
        reason_code="entry",
        policy_id=policy_id,
        policy_version=policy_version,
    )
    repo.update_intent_status(buy_id, IntentStatus.SUBMITTED)
    bo = repo.insert_order(
        intent_id=buy_id,
        broker_order_id=f"ord-{buy_id}",
        symbol=symbol,
        side=Side.BUY,
        qty=buy_qty,
        px=entry_px,
    )
    repo.record_fill(bo, buy_qty, entry_px)
    repo.insert_intent(
        intent_id=sell_id,
        trade_date=trade_date,
        symbol=symbol,
        side=Side.SELL,
        qty=sell_qty,
        priority=2,
        order_style=OrderStyle.MARKETISH,
        limit_price=None,
        reason_code=exit_reason,
        policy_id=policy_id,
        policy_version=policy_version,
    )
    repo.update_intent_status(sell_id, IntentStatus.SUBMITTED)
    so = repo.insert_order(
        intent_id=sell_id,
        broker_order_id=f"ord-{sell_id}",
        symbol=symbol,
        side=Side.SELL,
        qty=sell_qty,
        px=exit_px,
    )
    repo.record_fill(so, sell_qty, exit_px)


def test_m2_aggregate_per_policy_version(repo: LedgerRepository):
    """M2: 同一日の (P1, v1) で勝ちトレード 2 件・負け 1 件・ブレーク
    イーブン 0 件 → realized_pnl が計算され win_rate が求まる。"""
    _seed(repo, "P1")
    _round_trip(
        repo,
        symbol="US.AAA",
        entry_px=100.0,
        exit_px=110.0,
        policy_id="P1",
        policy_version=1,
    )  # +100
    _round_trip(
        repo,
        symbol="US.BBB",
        entry_px=200.0,
        exit_px=220.0,
        policy_id="P1",
        policy_version=1,
    )  # +200
    _round_trip(
        repo,
        symbol="US.CCC",
        entry_px=50.0,
        exit_px=40.0,
        policy_id="P1",
        policy_version=1,
    )  # -100

    rows = repo.compute_performance_for_day("2026-07-22")
    assert len(rows) == 1
    r = rows[0]
    assert r["trade_count"] == 3
    assert r["win_count"] == 2
    assert r["loss_count"] == 1
    assert r["realized_pnl"] == pytest.approx(200.0)
    assert r["win_rate"] == pytest.approx(2.0 / 3 * 100.0)
    assert r["policy_id"] == "P1"
    assert r["policy_version"] == 1


def test_m2_separates_per_policy_version(repo: LedgerRepository):
    """M2 補助: 同一日・複数 Policy/version は別行で集計される。"""
    repo.upsert_policy("P1", 1, "active", capital_share=1.0)
    repo.upsert_policy("P1", 2, "active", capital_share=1.0)
    _round_trip(
        repo,
        symbol="US.AAA",
        entry_px=100.0,
        exit_px=110.0,
        policy_id="P1",
        policy_version=1,
    )
    _round_trip(
        repo,
        symbol="US.BBB",
        entry_px=100.0,
        exit_px=90.0,
        policy_id="P1",
        policy_version=2,
    )

    rows = repo.compute_performance_for_day("2026-07-22")
    assert len(rows) == 2
    by_ver = {row["policy_version"]: row for row in rows}
    assert by_ver[1]["realized_pnl"] == pytest.approx(100.0)
    assert by_ver[1]["trade_count"] == 1
    assert by_ver[1]["win_count"] == 1
    assert by_ver[2]["realized_pnl"] == pytest.approx(-100.0)
    assert by_ver[2]["trade_count"] == 1
    assert by_ver[2]["loss_count"] == 1


def test_m2_idempotent_aggregate_recompute(repo: LedgerRepository):
    """M2 補助: 同じ trade_date で compute_performance_for_day を 2 回
    実行しても UPSERT で値が更新され、行が重複しない。"""
    _seed(repo, "P1")
    _round_trip(
        repo,
        symbol="US.AAA",
        entry_px=100.0,
        exit_px=110.0,
        policy_id="P1",
        policy_version=1,
    )
    repo.compute_performance_for_day("2026-07-22")
    rows_2 = repo.compute_performance_for_day("2026-07-22")
    assert len(rows_2) == 1
    assert rows_2[0]["trade_count"] == 1


def test_m2_no_trades_produces_empty_snapshot(repo: LedgerRepository):
    """M2 補助: trade が無い日は空 (行なし) を返す。"""
    repo.compute_performance_for_day("2026-07-22")
    assert repo.list_performance_snapshots(trade_date="2026-07-22") == []


def test_m2_filter_listing(repo: LedgerRepository):
    """list_performance_snapshots の trade_date / policy_id フィルタ検証。"""
    _seed(repo, "P1")
    _round_trip(repo, symbol="US.AAA", entry_px=100.0, exit_px=110.0)
    repo.compute_performance_for_day("2026-07-22")
    assert len(repo.list_performance_snapshots(trade_date="2026-07-22")) == 1
    assert len(repo.list_performance_snapshots(policy_id="P1")) == 1
    assert len(repo.list_performance_snapshots(policy_id="missing")) == 0
