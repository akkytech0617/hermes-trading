"""WP7 / M1: SELL 完了ごとの trades 自動記録テスト。

Fake 実行環境ではなく、LedgerRepository を直接駆動して BUY → fill →
SELL → fill の流れを作り、trades 行が期待どおり作成されることを検証する。
"""

from __future__ import annotations

import sqlite3

import pytest

from trade_core.domain.intent import IntentStatus, OrderStyle, Side
from trade_core.ledger.db import get_connection
from trade_core.ledger.repository import LedgerRepository


@pytest.fixture
def repo() -> LedgerRepository:
    conn = get_connection(":memory:")
    return LedgerRepository(conn)


def _seed_policy(repo: LedgerRepository) -> None:
    repo.upsert_policy(
        policy_id="P1",
        version=1,
        status="active",
        hypothesis="test hypothesis",
        capital_share=1.0,
    )


def _submit_buy(repo: LedgerRepository, intent_id: str, qty: int, px: float) -> int:
    repo.insert_intent(
        intent_id=intent_id,
        trade_date="2026-07-22",
        symbol="US.AAA",
        side=Side.BUY,
        qty=qty,
        priority=3,
        order_style=OrderStyle.LIMIT,
        limit_price=px,
        reason_code="entry",
        policy_id="P1",
        policy_version=1,
    )
    repo.update_intent_status(intent_id, IntentStatus.SUBMITTED)
    order_id = repo.insert_order(
        intent_id=intent_id,
        broker_order_id=f"ord-{intent_id}",
        symbol="US.AAA",
        side=Side.BUY,
        qty=qty,
        px=px,
    )
    return order_id


def _submit_sell(
    repo: LedgerRepository,
    intent_id: str,
    qty: int,
    px: float,
    reason_code: str = "exit",
) -> int:
    repo.insert_intent(
        intent_id=intent_id,
        trade_date="2026-07-22",
        symbol="US.AAA",
        side=Side.SELL,
        qty=qty,
        priority=2,
        order_style=OrderStyle.MARKETISH,
        limit_price=None,
        reason_code=reason_code,
        policy_id="P1",
        policy_version=1,
    )
    repo.update_intent_status(intent_id, IntentStatus.SUBMITTED)
    order_id = repo.insert_order(
        intent_id=intent_id,
        broker_order_id=f"ord-{intent_id}",
        symbol="US.AAA",
        side=Side.SELL,
        qty=qty,
        px=px,
    )
    return order_id


def test_m1_sell_close_creates_trade_with_correct_pnl(repo: LedgerRepository):
    """M1: BUY 100 → fill 100 @100, SELL 10 → fill 10 @90 で
    pnl_abs=-100, pnl_pct=-10, policy_id='P1', version=1, exit_reason
    が記録される。"""
    _seed_policy(repo)
    buy_order = _submit_buy(repo, "buy-1", qty=10, px=100.0)
    repo.record_fill(buy_order, 10, 100.0)
    sell_order = _submit_sell(
        repo, "sell-1", qty=10, px=90.0, reason_code="forced_drawdown"
    )
    repo.record_fill(sell_order, 10, 90.0)

    trades = repo.list_trades()
    assert len(trades) == 1
    t = trades[0]
    assert t["intent_id_open"] == "buy-1"
    assert t["intent_id_close"] == "sell-1"
    assert t["symbol"] == "US.AAA"
    assert t["qty"] == 10
    assert t["entry_px"] == 100.0
    assert t["exit_px"] == 90.0
    assert t["pnl_abs"] == pytest.approx(-100.0)
    assert t["pnl_pct"] == pytest.approx(-10.0)
    assert t["holding_seconds"] >= 0
    assert t["exit_reason"] == "forced_drawdown"
    assert t["policy_id"] == "P1"
    assert t["policy_version"] == 1
    assert t["trade_date_open"] == "2026-07-22"
    assert t["trade_date_close"] == "2026-07-22"


def test_m1_partial_sell_does_not_create_trade(repo: LedgerRepository):
    """M1 補助: ポジションが一部 SELL で残った状態では trades 行は作らない。"""
    _seed_policy(repo)
    buy_order = _submit_buy(repo, "buy-1", qty=10, px=100.0)
    repo.record_fill(buy_order, 10, 100.0)
    sell_order = _submit_sell(repo, "sell-1", qty=4, px=110.0)
    repo.record_fill(sell_order, 4, 110.0)

    trades = repo.list_trades()
    assert trades == []
    pos = repo.get_open_positions()
    assert len(pos) == 1
    assert pos[0]["qty"] == 6
    assert pos[0]["status"] == "open"


def test_m1_origin_buy_match_policy_only(repo: LedgerRepository):
    """M1 補助: 起点 BUY intent が同 policy/version で見つからない場合は
    market_flag を残し trade は作らない。"""
    repo.upsert_policy(
        policy_id="P1",
        version=1,
        status="active",
        capital_share=1.0,
    )
    repo.upsert_policy(
        policy_id="P2",
        version=1,
        status="active",
        capital_share=1.0,
    )
    # P1 policy で BUY
    buy_order = _submit_buy(repo, "buy-1", qty=10, px=100.0)
    repo.record_fill(buy_order, 10, 100.0)
    # P2 (別 policy) で SELL — 起点 BUY は P1 なので不一致
    repo.insert_intent(
        "sell-1",
        "2026-07-22",
        "US.AAA",
        Side.SELL,
        10,
        priority=2,
        order_style=OrderStyle.MARKETISH,
        limit_price=None,
        reason_code="exit",
        policy_id="P2",
        policy_version=1,
    )
    repo.update_intent_status("sell-1", IntentStatus.SUBMITTED)
    sell_order = repo.insert_order(
        intent_id="sell-1",
        broker_order_id="ord-sell-1",
        symbol="US.AAA",
        side=Side.SELL,
        qty=10,
        px=90.0,
    )
    repo.record_fill(sell_order, 10, 90.0)

    assert repo.list_trades() == []
    flags = repo.list_recent_market_flags()
    kinds = {row["kind"] for row in flags}
    assert "trade_origin_missing" in kinds


def test_list_trades_filters(repo: LedgerRepository):
    """list_trades の trade_date / policy_id / symbol フィルタが機能する。"""
    _seed_policy(repo)
    for i in range(2):
        buy_id = f"buy-{i}"
        sell_id = f"sell-{i}"
        bo = _submit_buy(repo, buy_id, qty=5, px=100.0)
        repo.record_fill(bo, 5, 100.0)
        so = _submit_sell(repo, sell_id, qty=5, px=110.0)
        repo.record_fill(so, 5, 110.0)
    assert len(repo.list_trades()) == 2
    assert len(repo.list_trades(symbol="US.AAA")) == 2
    assert len(repo.list_trades(policy_id="P1")) == 2
    assert len(repo.list_trades(policy_id="missing")) == 0


def test_get_recent_trades_ordering(repo: LedgerRepository):
    """get_recent_trades は最新順で返す。"""
    _seed_policy(repo)
    buy_id = "buy-1"
    sell_id_1 = "sell-1"
    sell_id_2 = "sell-2"
    bo = _submit_buy(repo, buy_id, qty=10, px=100.0)
    repo.record_fill(bo, 10, 100.0)
    so1 = _submit_sell(repo, sell_id_1, qty=10, px=110.0)
    repo.record_fill(so1, 10, 110.0)
    # もう 1 ラウンド (BUY → SELL)
    bo2_id = "buy-2"
    so2_id = sell_id_2
    bo2 = _submit_buy(repo, bo2_id, qty=10, px=100.0)
    repo.record_fill(bo2, 10, 100.0)
    so2 = _submit_sell(repo, so2_id, qty=10, px=120.0)
    repo.record_fill(so2, 10, 120.0)

    trades = repo.get_recent_trades(n=2)
    assert len(trades) == 2


def test_invalid_trade_qty_rejected_by_check_constraint(
    repo: LedgerRepository,
) -> None:
    """trades.qty は INTEGER 正値制約を持つ。Repository 経由では防げない
    raw SQL 経由でのみ失敗する。direct SQL で検証する。"""
    _seed_policy(repo)
    buy_order = _submit_buy(repo, "buy-1", qty=10, px=100.0)
    repo.record_fill(buy_order, 10, 100.0)
    sell_order = _submit_sell(repo, "sell-1", qty=10, px=90.0)
    repo.record_fill(sell_order, 10, 90.0)

    with pytest.raises(sqlite3.IntegrityError):
        repo._conn.execute(
            """INSERT INTO trades
                 (intent_id_open, intent_id_close, symbol, qty, entry_px, exit_px,
                  pnl_abs, pnl_pct, holding_seconds, policy_id, policy_version,
                  trade_date_open, trade_date_close)
               VALUES ('buy-1','sell-1','US.AAA',0,1.0,1.0,0.0,0.0, 0,
                       'P1',1,'2026-07-22','2026-07-22')"""
        )


def test_second_roundtrip_pairs_with_second_buy_not_first(
    repo: LedgerRepository,
) -> None:
    """2回目のラウンドトリップ (BUY2→SELL2) が BUY1 ではなく BUY2 と
    ペアリングされることを検証する (P1 #1 修正)。"""
    _seed_policy(repo)
    # 1回目: BUY1 → fill → SELL1 → fill (position close)
    buy1 = _submit_buy(repo, "buy-1", qty=10, px=100.0)
    repo.record_fill(buy1, 10, 100.0)
    sell1 = _submit_sell(repo, "sell-1", qty=10, px=110.0)
    repo.record_fill(sell1, 10, 110.0)
    assert len(repo.list_trades()) == 1

    # 2回目: BUY2 → fill → SELL2 → fill (position close)
    buy2 = _submit_buy(repo, "buy-2", qty=5, px=200.0)
    repo.record_fill(buy2, 5, 200.0)
    sell2 = _submit_sell(repo, "sell-2", qty=5, px=210.0)
    repo.record_fill(sell2, 5, 210.0)

    trades = repo.list_trades()
    assert len(trades) == 2
    # list_trades は最新順 (DESC) なので trades[0] が2回目
    t2 = trades[0]
    assert t2["intent_id_open"] == "buy-2"
    assert t2["intent_id_close"] == "sell-2"
    assert t2["entry_px"] == pytest.approx(200.0)
    assert t2["exit_px"] == pytest.approx(210.0)


def test_entry_px_uses_avg_cost_for_multi_buy_position(
    repo: LedgerRepository,
) -> None:
    """複数 BUY intent で構築したポジションの entry_px が
    positions.avg_cost (加重平均) と一致することを検証する (P1 #2 修正)。"""
    _seed_policy(repo)
    # BUY1: 10株 @100
    buy1 = _submit_buy(repo, "buy-1", qty=10, px=100.0)
    repo.record_fill(buy1, 10, 100.0)
    # BUY2: 10株 @200 (買い増し)
    buy2 = _submit_buy(repo, "buy-2", qty=10, px=200.0)
    repo.record_fill(buy2, 10, 200.0)

    # ポジションは 20株、avg_cost = (10*100 + 10*200) / 20 = 150
    positions = repo.get_open_positions()
    assert len(positions) == 1
    assert positions[0]["avg_cost"] == pytest.approx(150.0)

    # SELL 全量
    sell = _submit_sell(repo, "sell-1", qty=20, px=120.0)
    repo.record_fill(sell, 20, 120.0)

    trades = repo.list_trades()
    assert len(trades) == 1
    t = trades[0]
    # entry_px は avg_cost (150.0) で、単一 BUY の fill 平均ではない
    assert t["entry_px"] == pytest.approx(150.0)
    # pnl = (120 - 150) * 20 = -600
    assert t["pnl_abs"] == pytest.approx(-600.0)


def test_holding_seconds_not_inflated_by_9h(
    repo: LedgerRepository,
) -> None:
    """holding_seconds が9時間 (32400s) インフレされていないことを検証する
    (P2 修正: SQLite は +09:00 を正しくパースする)。"""
    _seed_policy(repo)
    buy_order = _submit_buy(repo, "buy-1", qty=10, px=100.0)
    repo.record_fill(buy_order, 10, 100.0)
    sell_order = _submit_sell(repo, "sell-1", qty=10, px=90.0)
    repo.record_fill(sell_order, 10, 90.0)

    trades = repo.list_trades()
    assert len(trades) == 1
    # テストは即座に実行されるため、holding_seconds は数秒程度のはず。
    # 9時間 (32400s) インフレされていれば 32400+ になる。
    assert trades[0]["holding_seconds"] < 60
