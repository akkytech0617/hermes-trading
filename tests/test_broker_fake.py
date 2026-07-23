"""FakeBroker のテスト（B1〜B3 + 防御テスト）。

意図: テストは完全に FakeBroker のみで完結し、OpenD / subprocess / DB には
一切触らない。LIVE marker は付けない（CI で必ず実行される）。
"""

from __future__ import annotations

import pytest

from trade_core.broker.errors import (
    InsufficientCashError,
    OrderRejectedError,
    OversellBrokerError,
    UnknownSymbolError,
)
from trade_core.broker.fake import FakeBroker
from trade_core.broker.types import PlaceOrderRequest

# ── B1: Fake quotes ────────────────────────────────────────────────────


class TestFakeQuotes:
    def test_b1_quote_for_configured_symbol(self):
        """設定済み symbol は Quote(last=p, invalid=False) を返す。"""
        fb = FakeBroker(last_prices={"US.AAPL": 150.0})
        result = fb.quotes(["US.AAPL"])
        assert "US.AAPL" in result
        q = result["US.AAPL"]
        assert q.last == 150.0
        assert q.invalid is False

    def test_b1_quote_for_unconfigured_symbol(self):
        """未設定 symbol は Quote(invalid=True, last=0)。"""
        fb = FakeBroker()
        result = fb.quotes(["US.XYZ"])
        assert result["US.XYZ"].invalid is True
        assert result["US.XYZ"].last == 0.0

    def test_b1_bare_ticker_normalized(self):
        """quotes は受け取った symbol を normalize する（防御）。"""
        fb = FakeBroker(last_prices={"US.AAPL": 150.0})
        result = fb.quotes(["aapl"])
        assert "US.AAPL" in result

    def test_quotes_multiple_symbols(self):
        fb = FakeBroker(last_prices={"US.AAPL": 150.0, "US.MSFT": 280.0})
        result = fb.quotes(["US.AAPL", "US.MSFT", "US.QQQ"])
        assert result["US.AAPL"].invalid is False
        assert result["US.MSFT"].invalid is False
        assert result["US.QQQ"].invalid is True


# ── B2: Fake MARKETISH SELL fills at last ──────────────────────────────


class TestFakeMarketishFill:
    def test_b2_marketish_sell_fills_at_last(self):
        """MARKETISH SELL は ``last * (1 - slip)`` で即 fill、poll で全数報告。"""
        fb = FakeBroker(
            last_prices={"US.AAPL": 100.0},
            initial_cash=1000.0,
            initial_positions={"US.AAPL": (2, 90.0)},
        )
        req = PlaceOrderRequest(
            symbol="US.AAPL", side="SELL", qty=2, order_style="MARKETISH"
        )
        result = fb.place(req)
        assert result.status == "filled"
        # 内部で約定価格が記録される（slip 適用後）
        status = fb.poll_order(result.broker_order_id)
        assert status.status == "filled"
        assert status.filled_qty == 2
        assert status.avg_px == pytest.approx(100.0 * (1.0 - 0.005))

    def test_marketish_buy_fills_at_last(self):
        """MARKETISH BUY は ``last * (1 + slip)`` 即 fill。"""
        fb = FakeBroker(last_prices={"US.AAPL": 100.0}, initial_cash=10000.0)
        req = PlaceOrderRequest(
            symbol="US.AAPL", side="BUY", qty=2, order_style="MARKETISH"
        )
        result = fb.place(req)
        assert result.status == "filled"
        status = fb.poll_order(result.broker_order_id)
        assert status.avg_px == pytest.approx(100.0 * (1.0 + 0.005))

    def test_marketish_sell_reduces_position(self):
        fb = FakeBroker(
            last_prices={"US.AAPL": 100.0},
            initial_cash=500.0,
            initial_positions={"US.AAPL": (3, 80.0)},
        )
        req = PlaceOrderRequest(
            symbol="US.AAPL", side="SELL", qty=3, order_style="MARKETISH"
        )
        result = fb.place(req)
        assert result.status == "filled"
        pos = fb.positions()
        assert pos == []  # 全株を売却したので建玉なし（qty==0 は positions から除外）

    def test_marketish_buy_increases_cash_outflow(self):
        """MARKETISH BUY で現金が想定どおり減る。"""
        fb = FakeBroker(last_prices={"US.AAPL": 100.0}, initial_cash=1000.0)
        before = fb.cash()
        req = PlaceOrderRequest(
            symbol="US.AAPL", side="BUY", qty=2, order_style="MARKETISH"
        )
        fb.place(req)
        # 100 * 1.005 * 2 = 201.0
        assert fb.cash() == pytest.approx(before - 201.0)


# ── B3: Fake LIMIT BUY non-touch → submitted ─────────────────────────


class TestFakeLimitFill:
    def test_b3_limit_buy_below_last_stays_submitted(self):
        """LIMIT BUY: limit < last → submitted のまま、fill なし。"""
        fb = FakeBroker(last_prices={"US.AAPL": 100.0}, initial_cash=10000.0)
        req = PlaceOrderRequest(
            symbol="US.AAPL",
            side="BUY",
            qty=1,
            order_style="LIMIT",
            limit_price=99.0,
        )
        result = fb.place(req)
        assert result.status == "submitted"
        status = fb.poll_order(result.broker_order_id)
        assert status.status == "submitted"
        assert status.filled_qty == 0

    def test_limit_buy_at_or_above_last_fills(self):
        """LIMIT BUY: limit >= last → 即 fill。"""
        fb = FakeBroker(last_prices={"US.AAPL": 100.0}, initial_cash=10000.0)
        req = PlaceOrderRequest(
            symbol="US.AAPL",
            side="BUY",
            qty=2,
            order_style="LIMIT",
            limit_price=100.0,
        )
        result = fb.place(req)
        assert result.status == "filled"
        status = fb.poll_order(result.broker_order_id)
        assert status.filled_qty == 2
        assert status.avg_px == 100.0  # 指値で約定

    def test_limit_sell_above_last_stays_submitted(self):
        """LIMIT SELL: limit > last → submitted 維持。"""
        fb = FakeBroker(
            last_prices={"US.AAPL": 100.0},
            initial_positions={"US.AAPL": (2, 80.0)},
        )
        req = PlaceOrderRequest(
            symbol="US.AAPL",
            side="SELL",
            qty=2,
            order_style="LIMIT",
            limit_price=110.0,
        )
        result = fb.place(req)
        assert result.status == "submitted"

    def test_limit_sell_at_or_below_last_fills(self):
        """LIMIT SELL: limit <= last → 即 fill。"""
        fb = FakeBroker(
            last_prices={"US.AAPL": 100.0},
            initial_positions={"US.AAPL": (2, 80.0)},
        )
        req = PlaceOrderRequest(
            symbol="US.AAPL",
            side="SELL",
            qty=2,
            order_style="LIMIT",
            limit_price=100.0,
        )
        result = fb.place(req)
        assert result.status == "filled"


# ── Reject / oversell / insufficient cash ─────────────────────────────


class TestFakeRejections:
    def test_rejects_map_raises_order_rejected(self):
        """rejects map の該当 symbol は OrderRejectedError。"""
        fb = FakeBroker(
            last_prices={"US.AAPL": 100.0},
            initial_cash=10000.0,
            rejects={"US.AAPL": "risk block"},
        )
        req = PlaceOrderRequest(
            symbol="US.AAPL",
            side="BUY",
            qty=1,
            order_style="MARKETISH",
        )
        with pytest.raises(OrderRejectedError, match="risk"):
            fb.place(req)
        # 拒否されても、内部状態は rejected として記録される
        assert any(o.status == "rejected" for o in fb.orders.values())

    def test_oversell_raises(self):
        """保有量を超える SELL は OversellBrokerError。"""
        fb = FakeBroker(
            last_prices={"US.AAPL": 100.0},
            initial_positions={"US.AAPL": (1, 80.0)},
        )
        req = PlaceOrderRequest(
            symbol="US.AAPL",
            side="SELL",
            qty=2,
            order_style="MARKETISH",
        )
        with pytest.raises(OversellBrokerError, match="Oversell"):
            fb.place(req)

    def test_sell_without_position_raises(self):
        """未保有の SELL は OversellBrokerError。"""
        fb = FakeBroker(last_prices={"US.AAPL": 100.0})
        req = PlaceOrderRequest(
            symbol="US.AAPL",
            side="SELL",
            qty=1,
            order_style="MARKETISH",
        )
        with pytest.raises(OversellBrokerError):
            fb.place(req)

    def test_insufficient_cash_raises(self):
        """現金不足の BUY は InsufficientCashError。"""
        fb = FakeBroker(last_prices={"US.AAPL": 100.0}, initial_cash=10.0)
        req = PlaceOrderRequest(
            symbol="US.AAPL",
            side="BUY",
            qty=5,
            order_style="MARKETISH",
        )
        with pytest.raises(InsufficientCashError):
            fb.place(req)

    def test_unknown_symbol_raises(self):
        """未設定 symbol への注文は UnknownSymbolError。"""
        fb = FakeBroker()
        req = PlaceOrderRequest(
            symbol="US.QQQ",
            side="BUY",
            qty=1,
            order_style="MARKETISH",
        )
        with pytest.raises(UnknownSymbolError):
            fb.place(req)


# ── Cancel / positions / cash ────────────────────────────────────────


class TestFakeCancelAndStatus:
    def test_cancel_submitted(self):
        """submitted を cancel → cancelled。"""
        fb = FakeBroker(last_prices={"US.AAPL": 100.0}, initial_cash=10000.0)
        req = PlaceOrderRequest(
            symbol="US.AAPL",
            side="BUY",
            qty=1,
            order_style="LIMIT",
            limit_price=99.0,  # 届かない
        )
        result = fb.place(req)
        assert result.status == "submitted"
        fb.cancel(result.broker_order_id)
        status = fb.poll_order(result.broker_order_id)
        assert status.status == "cancelled"

    def test_cancel_unknown_order_raises(self):
        fb = FakeBroker()
        with pytest.raises(ValueError, match="not found"):
            fb.cancel("nope")

    def test_positions_view(self):
        fb = FakeBroker(
            last_prices={"US.AAPL": 100.0, "US.MSFT": 200.0},
            initial_positions={"US.AAPL": (2, 90.0), "US.MSFT": (1, 180.0)},
        )
        positions = fb.positions()
        assert len(positions) == 2
        symbols = sorted(p.symbol for p in positions)
        assert symbols == ["US.AAPL", "US.MSFT"]

    def test_cash_view(self):
        fb = FakeBroker(initial_cash=12345.6)
        assert fb.cash() == 12345.6

    def test_per_contract_buy_uses_limit_price(self):
        """LIMIT BUY 約定価格は limit_price（last ではない）。

        limit >= last なので即時約定。last は 100、limit は 110 で
        約定価格は 110（指値）になる。
        """
        fb = FakeBroker(last_prices={"US.AAPL": 100.0}, initial_cash=10000.0)
        req = PlaceOrderRequest(
            symbol="US.AAPL",
            side="BUY",
            qty=2,
            order_style="LIMIT",
            limit_price=110.0,
        )
        result = fb.place(req)
        status = fb.poll_order(result.broker_order_id)
        assert status.status == "filled"
        assert status.avg_px == 110.0

    def test_uuid_id_seq(self):
        """place ごとに新しい broker_order_id が採番される。"""
        fb = FakeBroker(last_prices={"US.AAPL": 100.0}, initial_cash=10000.0)
        req = PlaceOrderRequest(
            symbol="US.AAPL",
            side="BUY",
            qty=1,
            order_style="MARKETISH",
        )
        ids = {fb.place(req).broker_order_id for _ in range(5)}
        assert len(ids) == 5

    def test_weighted_avg_cost_on_multiple_buys(self):
        """複数回 BUY で加重平均原価。

        last=80、両 limit が >= last で両方約定する。
        - 1回目: limit=90, qty=2 → 約定価格 90
        - 2回目: limit=110, qty=1 → 約定価格 110
        - 加重平均: (2*90 + 1*110) / 3 = 96.67
        """
        fb = FakeBroker(last_prices={"US.AAPL": 80.0}, initial_cash=100000.0)
        for px, qty in [(90.0, 2), (110.0, 1)]:
            req = PlaceOrderRequest(
                symbol="US.AAPL",
                side="BUY",
                qty=qty,
                order_style="LIMIT",
                limit_price=px,
            )
            fb.place(req)
        positions = fb.positions()
        assert len(positions) == 1
        assert positions[0].qty == 3
        assert positions[0].avg_cost == pytest.approx((180.0 + 110.0) / 3.0)


# ── Phase B fixes ──────────────────────────────────────────────────────


class TestFakeBrokerSellCashAtFillPrice:
    """B3: SELL 時の cash クレジットが fill 価格で行われることを検証する。"""

    def test_sell_cash_matches_fill_price_not_last_price(self):
        """LIMIT SELL @120 で fill した場合、cash は qty*120 でなく
        qty*last_price で増加する問題を検証する (P1 B3 修正)。"""
        fb = FakeBroker(
            last_prices={"US.AAPL": 100.0},
            initial_cash=10000.0,
            initial_positions={"US.AAPL": (10, 100.0)},
        )
        # LIMIT SELL 10株 @120 (last=100 なので price <= last ではないが、
        # MARKETISH で SELL すると slippage 適済み price で即時 fill)
        # 代わりに last を 130 にして LIMIT SELL @120 が即時 fill するようにする
        fb.set_last_price("US.AAPL", 130.0)
        req = PlaceOrderRequest(
            symbol="US.AAPL",
            side="SELL",
            qty=10,
            order_style="LIMIT",
            limit_price=120.0,
        )
        fb.place(req)
        # cash は 10000 + 10*120 = 11200 になるべき (10*100 ではない)
        assert fb.cash() == pytest.approx(10000.0 + 10 * 120.0)

    def test_sell_cash_matches_marketish_fill_price(self):
        """MARKETISH SELL の場合、cash は slippage 適用後の price で
        クレジットされることを検証する。"""
        fb = FakeBroker(
            last_prices={"US.AAPL": 100.0},
            initial_cash=5000.0,
            initial_positions={"US.AAPL": (10, 100.0)},
            slip=0.01,
        )
        req = PlaceOrderRequest(
            symbol="US.AAPL",
            side="SELL",
            qty=10,
            order_style="MARKETISH",
        )
        fb.place(req)
        # MARKETISH SELL price = 100 * (1 - 0.01) = 99.0
        # cash = 5000 + 10 * 99 = 5990
        assert fb.cash() == pytest.approx(5000.0 + 10 * 99.0)
