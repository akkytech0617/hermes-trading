"""Broker 層で使用する不変データ型。

`Quote`、`PlaceOrderRequest`、`PlaceOrderResult`、`OrderStatus`、
`BrokerPosition` の 5 種類を定義する。全て frozen dataclass。
Runtime（WP5）と FakeBroker / OpenDBroker 共通の語彙として使われる。
"""

from __future__ import annotations

from dataclasses import dataclass

from trade_core.domain.intent import OrderStyle, Side
from trade_core.domain.symbols import normalize_symbol

# ── 数量ガード（bool 除外・正の整数） ──────────────────────────────────────


def _validate_qty(qty: int) -> int:
    """数量が正の整数（bool 除外）であることを検証して返す。"""
    if isinstance(qty, bool) or not isinstance(qty, int):
        raise ValueError(f"qty must be an integer, got {qty!r}")
    if qty <= 0:
        raise ValueError(f"qty must be positive, got {qty}")
    return qty


# ── Quote ──────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Quote:
    """ブローカーから返る価格スナップショット。"""

    symbol: str
    last: float
    invalid: bool = False  # True ⇒ last<=0 / 安全側で skip + flag

    def __post_init__(self) -> None:
        # symbol は呼び出し側で正規化済みを想定するが、防御的に正規化する
        object.__setattr__(self, "symbol", normalize_symbol(self.symbol))


# ── PlaceOrderRequest ───────────────────────────────────────────────────


@dataclass(frozen=True)
class PlaceOrderRequest:
    """執行リクエスト。Runtime → Broker に渡す単位。"""

    symbol: str
    side: str
    qty: int
    order_style: str
    limit_price: float | None = None
    reason_code: str = ""
    intent_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "symbol", normalize_symbol(self.symbol))
        if self.side not in {Side.BUY, Side.SELL}:
            raise ValueError(f"unknown side: {self.side!r}")
        if self.order_style not in {
            OrderStyle.LIMIT,
            OrderStyle.MARKETISH,
        }:
            raise ValueError(f"unknown order_style: {self.order_style!r}")
        _validate_qty(self.qty)
        if self.order_style == OrderStyle.LIMIT:
            if self.limit_price is None or self.limit_price <= 0:
                raise ValueError(
                    f"LIMIT order requires positive limit_price, "
                    f"got {self.limit_price!r}"
                )


# ── PlaceOrderResult ────────────────────────────────────────────────────


@dataclass(frozen=True)
class PlaceOrderResult:
    """執行直後の結果。submitted で返り、fill は別経路（poll_order / record_fill）。"""

    broker_order_id: str
    status: str  # "submitted" or "rejected"
    note: str = ""


# ── OrderStatus ─────────────────────────────────────────────────────────


@dataclass(frozen=True)
class OrderStatus:
    """注文の現在状態。"""

    broker_order_id: str
    status: (
        str  # submitted / partially_filled / filled / rejected / cancelled / expired
    )
    filled_qty: int = 0
    avg_px: float | None = None
    note: str = ""

    def __post_init__(self) -> None:
        # filled_qty は未約定時に 0 を許容する（int・bool 除外）
        if isinstance(self.filled_qty, bool) or not isinstance(self.filled_qty, int):
            raise ValueError(f"filled_qty must be an integer, got {self.filled_qty!r}")
        if self.filled_qty < 0:
            raise ValueError(f"filled_qty must be non-negative, got {self.filled_qty}")


# ── BrokerPosition ──────────────────────────────────────────────────────


@dataclass(frozen=True)
class BrokerPosition:
    """ブローカーが報告する建玉（DB ではなく broker view）。"""

    symbol: str
    qty: int
    avg_cost: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "symbol", normalize_symbol(self.symbol))
        if self.qty < 0:
            raise ValueError(f"position qty must be non-negative, got {self.qty}")
        if self.avg_cost < 0:
            raise ValueError(
                f"position avg_cost must be non-negative, got {self.avg_cost}"
            )


# ── 公開 ──────────────────────────────────────────────────────────────


__all__ = [
    "BrokerPosition",
    "OrderStatus",
    "PlaceOrderRequest",
    "PlaceOrderResult",
    "Quote",
]
