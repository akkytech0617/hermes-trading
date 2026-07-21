"""Broker Port — 執行抽象化のための Protocol 定義。

Runtime / drain は ``BrokerPort`` 経由でしか執行しない。FakeBroker と
OpenDBroker の両方がこの Protocol を充足することで、テストと本番を差し替える
ことができる（D6: BUY limit / SELL (esp. forced) market-priority と整合）。
"""

from __future__ import annotations

from typing import Protocol

from trade_core.broker.types import (
    BrokerPosition,
    OrderStatus,
    PlaceOrderRequest,
    PlaceOrderResult,
    Quote,
)


class BrokerPort(Protocol):
    """執行ポートの最小 Protocol。"""

    def quotes(self, symbols: list[str]) -> dict[str, Quote]:
        """symbol リストに対する現在の Quote を返す（未提供は invalid Quote）。"""
        ...

    def place(self, req: PlaceOrderRequest) -> PlaceOrderResult:
        """注文を execution に送る。submitted で返り、fill は poll で確認。"""
        ...

    def cancel(self, broker_order_id: str) -> None:
        """注文をキャンセルする。"""
        ...

    def poll_order(self, broker_order_id: str) -> OrderStatus:
        """注文の最新状態を返す。"""
        ...

    def positions(self) -> list[BrokerPosition]:
        """ブローカーが把握している建玉一覧を返す。"""
        ...

    def cash(self) -> float:
        """利用可能な現金残高を返す。"""
        ...


__all__ = [
    "BrokerPort",
]
