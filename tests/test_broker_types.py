"""``trade_core.broker.types`` の不変条件テスト。

純粋テスト（DB / network 不要）。
"""

from __future__ import annotations

import pytest

from trade_core.broker.types import (
    BrokerPosition,
    OrderStatus,
    PlaceOrderRequest,
    PlaceOrderResult,
    Quote,
)


class TestQuote:
    def test_normalize_required(self):
        """symbol は US. プレフィックス必須（normalize_symbol 経由）。"""
        q = Quote(symbol="AAPL", last=150.0)
        assert q.symbol == "US.AAPL"

    def test_invalid_flag(self):
        """invalid=True で last<=0 の Quote を作る。"""
        q = Quote(symbol="US.AAPL", last=0.0, invalid=True)
        assert q.invalid is True

    def test_frozen(self):
        """frozen なので属性変更は不可。"""
        q = Quote(symbol="US.AAPL", last=100.0)
        with pytest.raises((AttributeError, Exception)):
            q.last = 200.0  # type: ignore[misc]


class TestPlaceOrderRequest:
    def test_basic_valid(self):
        req = PlaceOrderRequest(
            symbol="US.AAPL",
            side="BUY",
            qty=1,
            order_style="LIMIT",
            limit_price=100.0,
        )
        assert req.symbol == "US.AAPL"
        assert req.limit_price == 100.0

    def test_symbol_normalized(self):
        req = PlaceOrderRequest(
            symbol="aapl",
            side="BUY",
            qty=1,
            order_style="LIMIT",
            limit_price=100.0,
        )
        assert req.symbol == "US.AAPL"

    @pytest.mark.parametrize("bad_qty", [0, -1, -100])
    def test_qty_must_be_positive(self, bad_qty):
        with pytest.raises(ValueError, match="positive"):
            PlaceOrderRequest(
                symbol="US.ABC",
                side="BUY",
                qty=bad_qty,
                order_style="LIMIT",
                limit_price=10.0,
            )

    @pytest.mark.parametrize("bad_qty", [True, 1.5, "1", None])
    def test_qty_must_be_int_like(self, bad_qty):
        with pytest.raises(ValueError, match=r"integer|positive"):
            PlaceOrderRequest(
                symbol="US.ABC",
                side="BUY",
                qty=bad_qty,  # type: ignore[arg-type]
                order_style="LIMIT",
                limit_price=10.0,
            )

    def test_invalid_side_rejected(self):
        with pytest.raises(ValueError, match="side"):
            PlaceOrderRequest(
                symbol="US.AAPL",
                side="HOLD",
                qty=1,
                order_style="LIMIT",
                limit_price=10.0,
            )

    def test_invalid_order_style_rejected(self):
        with pytest.raises(ValueError, match="order_style"):
            PlaceOrderRequest(
                symbol="US.AAPL",
                side="BUY",
                qty=1,
                order_style="STOP",
                limit_price=10.0,
            )

    def test_limit_without_price_rejected(self):
        """LIMIT で limit_price が None か 0 以下は拒否。"""
        with pytest.raises(ValueError, match="limit_price"):
            PlaceOrderRequest(
                symbol="US.AAPL",
                side="BUY",
                qty=1,
                order_style="LIMIT",
                limit_price=None,
            )
        with pytest.raises(ValueError, match="limit_price"):
            PlaceOrderRequest(
                symbol="US.AAPL",
                side="BUY",
                qty=1,
                order_style="LIMIT",
                limit_price=0.0,
            )
        with pytest.raises(ValueError, match="limit_price"):
            PlaceOrderRequest(
                symbol="US.AAPL",
                side="BUY",
                qty=1,
                order_style="LIMIT",
                limit_price=-1.0,
            )

    def test_marketish_allows_no_limit_price(self):
        """MARKETISH は limit_price=None を許容。"""
        req = PlaceOrderRequest(
            symbol="US.AAPL",
            side="BUY",
            qty=1,
            order_style="MARKETISH",
            limit_price=None,
        )
        assert req.limit_price is None


class TestPlaceOrderResult:
    def test_basic(self):
        r = PlaceOrderResult(broker_order_id="ord-1", status="submitted")
        assert r.broker_order_id == "ord-1"
        assert r.status == "submitted"
        assert r.note == ""


class TestOrderStatus:
    def test_basic(self):
        s = OrderStatus(broker_order_id="ord-1", status="submitted")
        assert s.filled_qty == 0
        assert s.note == ""

    @pytest.mark.parametrize("bad_qty", [-1, -100])
    def test_negative_filled_qty_rejected(self, bad_qty):
        with pytest.raises(ValueError, match="non-negative"):
            OrderStatus(
                broker_order_id="ord-1",
                status="submitted",
                filled_qty=bad_qty,  # type: ignore[arg-type]
            )

    @pytest.mark.parametrize("bad_qty", [True, 1.5, "1", None])
    def test_non_int_filled_qty_rejected(self, bad_qty):
        """bool / float / 文字列 / None は拒否。"""
        with pytest.raises(ValueError, match="integer"):
            OrderStatus(
                broker_order_id="ord-1",
                status="submitted",
                filled_qty=bad_qty,  # type: ignore[arg-type]
            )

    def test_partial_fill_qty_positive_ok(self):
        s = OrderStatus(
            broker_order_id="ord-1",
            status="partially_filled",
            filled_qty=1,
            avg_px=99.5,
        )
        assert s.filled_qty == 1


class TestBrokerPosition:
    def test_basic_valid(self):
        p = BrokerPosition(symbol="US.AAPL", qty=2, avg_cost=100.0)
        assert p.symbol == "US.AAPL"
        assert p.qty == 2

    def test_zero_qty_allowed(self):
        """qty=0 は許容（flat ポジション用）。"""
        p = BrokerPosition(symbol="US.AAPL", qty=0, avg_cost=0.0)
        assert p.qty == 0

    @pytest.mark.parametrize("bad_qty", [-1, -100])
    def test_negative_qty_rejected(self, bad_qty):
        with pytest.raises(ValueError, match="non-negative"):
            BrokerPosition(symbol="US.AAPL", qty=bad_qty, avg_cost=10.0)

    def test_negative_avg_cost_rejected(self):
        with pytest.raises(ValueError, match="non-negative"):
            BrokerPosition(symbol="US.AAPL", qty=1, avg_cost=-1.0)

    def test_symbol_normalized(self):
        p = BrokerPosition(symbol="aapl", qty=1, avg_cost=10.0)
        assert p.symbol == "US.AAPL"
