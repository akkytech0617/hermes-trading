"""``trade_core.broker.errors`` の例外階層テスト。

階層関係の正しさのみを検証する（WP5 の drain がこの階層を前提に使う）。
"""

from __future__ import annotations

import pytest

from trade_core.broker.errors import (
    BrokerError,
    FatalBrokerError,
    InsufficientCashError,
    MarketClosedError,
    OrderRejectedError,
    OversellBrokerError,
    TransientBrokerError,
    UnknownSymbolError,
)


class TestHierarchy:
    def test_base_is_broker_error(self):
        """全ての例外は BrokerError の派生。"""
        for cls in (
            TransientBrokerError,
            FatalBrokerError,
            OrderRejectedError,
            InsufficientCashError,
            UnknownSymbolError,
            OversellBrokerError,
            MarketClosedError,
        ):
            assert issubclass(cls, BrokerError)

    def test_fatal_subclasses_are_fatal(self):
        """OrderRejected / InsufficientCash / UnknownSymbol / Oversell は Fatal。"""
        for cls in (
            OrderRejectedError,
            InsufficientCashError,
            UnknownSymbolError,
            OversellBrokerError,
        ):
            assert issubclass(cls, FatalBrokerError), cls.__name__

    def test_market_closed_is_transient(self):
        """MarketClosed は Transient（再試行可能）。"""
        assert issubclass(MarketClosedError, TransientBrokerError)
        # MarketClosed は Fatal ではない
        assert not issubclass(MarketClosedError, FatalBrokerError)

    def test_subclasses_are_distinct(self):
        """OrderRejected / InsufficientCash / UnknownSymbol / Oversell はそれぞれ独立。"""
        assert OrderRejectedError is not InsufficientCashError
        assert InsufficientCashError is not UnknownSymbolError
        assert UnknownSymbolError is not OversellBrokerError


class TestRaiseAndCatch:
    def test_can_catch_as_broker_error(self):
        """基底 BrokerError で一括 catch 可能。"""
        with pytest.raises(BrokerError):
            raise OrderRejectedError("rejected")

    def test_can_catch_transient(self):
        with pytest.raises(TransientBrokerError):
            raise MarketClosedError("market closed")

    def test_fatal_not_caught_by_transient(self):
        """Fatal は Transient として catch できない（drain マップの前提）。"""
        with pytest.raises(FatalBrokerError):
            try:
                raise OrderRejectedError("rejected")
            except TransientBrokerError:
                pytest.fail("Fatal must not be caught as Transient")
