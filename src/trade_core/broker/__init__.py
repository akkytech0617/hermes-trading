"""Broker 層の公開 API。

Runtime / drain は ``trade_core.broker`` から直接 re-export された型と
``FakeBroker`` / ``OpenDBroker`` のみを使う。サブモジュール詳細（特に
``opend``）を import する上位層は B4 テストで import graph 違反として検出される。
"""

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
from trade_core.broker.fake import FakeBroker
from trade_core.broker.port import BrokerPort
from trade_core.broker.types import (
    BrokerPosition,
    OrderStatus,
    PlaceOrderRequest,
    PlaceOrderResult,
    Quote,
)


def make_opend_broker(config: dict) -> BrokerPort:
    """OpenDBroker を生成する factory（上位層は opend を直接 import しない）。"""
    from trade_core.broker.opend import OpenDBroker

    return OpenDBroker(config)


__all__ = [
    "BrokerError",
    "BrokerPort",
    "BrokerPosition",
    "FatalBrokerError",
    "FakeBroker",
    "InsufficientCashError",
    "MarketClosedError",
    "OrderRejectedError",
    "OrderStatus",
    "OversellBrokerError",
    "PlaceOrderRequest",
    "PlaceOrderResult",
    "Quote",
    "TransientBrokerError",
    "UnknownSymbolError",
    "make_opend_broker",
]
