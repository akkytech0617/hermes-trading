"""FakeBroker — テスト専用の決定論的 Broker 実装。

DB / network / subprocess に一切依存せず、メモリ内の dict で状態を管理する。
WP5 以降の Runtime / drain テストで実行可能。
"""

from __future__ import annotations

import itertools
from typing import Mapping

from trade_core.broker.errors import (
    InsufficientCashError,
    OrderRejectedError,
    OversellBrokerError,
    UnknownSymbolError,
)
from trade_core.broker.types import (
    BrokerPosition,
    OrderStatus,
    PlaceOrderRequest,
    PlaceOrderResult,
    Quote,
)
from trade_core.domain.intent import OrderStyle, Side

_FILLABLE_STATUSES = frozenset({"submitted", "partially_filled", "filled"})
_TERMINAL_ORDER_STATUSES = frozenset({"filled", "rejected", "cancelled", "expired"})


class FakeBroker:
    """テスト用 Broker。設定可能な quote / reject / cash / position の map を保持。"""

    _id_seq = itertools.count(1)

    def __init__(
        self,
        last_prices: Mapping[str, float] | None = None,
        initial_cash: float = 0.0,
        initial_positions: Mapping[str, tuple[int, float]] | None = None,
        rejects: Mapping[str, str] | None = None,
        slip: float = 0.005,
    ) -> None:
        """FakeBroker を初期化する。

        Parameters
        ----------
        last_prices:
            正規化済み symbol ``US.XXX`` → 最終価格。Quote のソース。
        initial_cash:
            初期現金残高。
        initial_positions:
            正規化済み symbol ``US.XXX`` → ``(qty, avg_cost)`` の初期建玉。
        rejects:
            正規化済み symbol → 拒否理由。place() がこのマップに含まれる
            symbol を受け取ると ``OrderRejectedError`` を投げる。
        slip:
            MARKETISH のスリッページ率（既定 0.005 = 0.5%）。
        """
        self._last_prices: dict[str, float] = dict(last_prices or {})
        # 正規化済み symbol を強制する
        from trade_core.domain.symbols import normalize_symbol

        self._last_prices = {
            normalize_symbol(k): v for k, v in self._last_prices.items()
        }
        self._cash: float = float(initial_cash)
        self._positions: dict[str, tuple[int, float]] = {}
        for sym, (qty, cost) in (initial_positions or {}).items():
            nsym = normalize_symbol(sym)
            if qty < 0:
                raise ValueError(f"position qty must be non-negative: {sym}")
            self._positions[nsym] = (int(qty), float(cost))
        self._rejects: dict[str, str] = {
            normalize_symbol(k): v for k, v in (rejects or {}).items()
        }
        self._slip = float(slip)

        self._orders: dict[str, OrderStatus] = {}
        self._order_requests: dict[str, PlaceOrderRequest] = {}
        self._fills: list[tuple[str, int, float]] = []  # (oid, qty, px)

    # ── 状態検査 ──────────────────────────────────────────────────────────

    @property
    def orders(self) -> dict[str, OrderStatus]:
        """テスト用の内部状態ビュー。"""
        return dict(self._orders)

    @property
    def fills(self) -> list[tuple[str, int, float]]:
        """テスト用の約定履歴ビュー。"""
        return list(self._fills)

    def set_last_price(self, symbol: str, last: float) -> None:
        """テスト中に相場を進め、submitted Order を後続 poll で約定可能にする。"""
        from trade_core.domain.symbols import normalize_symbol

        self._last_prices[normalize_symbol(symbol)] = float(last)

    # ── Quotes ──────────────────────────────────────────────────────────

    def quotes(self, symbols: list[str]) -> dict[str, Quote]:
        from trade_core.domain.symbols import normalize_symbol

        result: dict[str, Quote] = {}
        for sym in symbols:
            nsym = normalize_symbol(sym)
            if nsym in self._last_prices and self._last_prices[nsym] > 0:
                result[nsym] = Quote(symbol=nsym, last=self._last_prices[nsym])
            else:
                result[nsym] = Quote(symbol=nsym, last=0.0, invalid=True)
        return result

    # ── Place ──────────────────────────────────────────────────────────

    def place(self, req: PlaceOrderRequest) -> PlaceOrderResult:
        from trade_core.domain.symbols import normalize_symbol

        sym = normalize_symbol(req.symbol)

        # --- 拒否チェック ---
        if sym in self._rejects:
            reason = self._rejects[sym]
            broker_order_id = self._new_order_id()
            self._orders[broker_order_id] = OrderStatus(
                broker_order_id=broker_order_id, status="rejected", note=reason
            )
            raise OrderRejectedError(f"{sym}: {reason}")

        last = self._last_prices.get(sym, 0.0)
        if last <= 0:
            raise UnknownSymbolError(
                f"No quote available for {sym}; cannot place order"
            )

        # --- スタイル別 price 決定 ---
        if req.order_style == OrderStyle.MARKETISH:
            if req.side == Side.BUY:
                price = last * (1.0 + self._slip)
            else:
                price = last * (1.0 - self._slip)
        else:  # LIMIT
            assert req.limit_price is not None
            price = req.limit_price

        # --- 再現可否判定 ---
        fills_now = self._fills_immediately(req, last, price)

        broker_order_id = self._new_order_id()
        self._order_requests[broker_order_id] = req

        if fills_now:
            # 即時 fill: 1 回で全数量
            self._record_fill(broker_order_id, req.qty, price)
            if req.side == Side.BUY:
                self._apply_internal_buy(sym, req.qty, price)
            else:
                self._apply_internal_sell(sym, req.qty, price)
            self._orders[broker_order_id] = OrderStatus(
                broker_order_id=broker_order_id,
                status="filled",
                filled_qty=req.qty,
                avg_px=price,
            )
        else:
            # 待機: submitted のまま残し、poll_order で進捗確認
            self._orders[broker_order_id] = OrderStatus(
                broker_order_id=broker_order_id,
                status="submitted",
                filled_qty=0,
            )

        return PlaceOrderResult(
            broker_order_id=broker_order_id,
            status=self._orders[broker_order_id].status,
        )

    # ── Cancel ─────────────────────────────────────────────────────────

    def cancel(self, broker_order_id: str) -> None:
        if broker_order_id not in self._orders:
            raise ValueError(f"Order not found: {broker_order_id}")
        current = self._orders[broker_order_id]
        if current.status in _TERMINAL_ORDER_STATUSES:
            # terminal 状態はそのまま返す（冪等）
            return
        self._orders[broker_order_id] = OrderStatus(
            broker_order_id=broker_order_id,
            status="cancelled",
            filled_qty=current.filled_qty,
            avg_px=current.avg_px,
            note=current.note or "cancelled",
        )

    # ── Poll ───────────────────────────────────────────────────────────

    def poll_order(self, broker_order_id: str) -> OrderStatus:
        if broker_order_id not in self._orders:
            raise ValueError(f"Order not found: {broker_order_id}")
        current = self._orders[broker_order_id]
        if current.status == "submitted":
            req = self._order_requests[broker_order_id]
            last = self._last_prices.get(req.symbol, 0.0)
            if last > 0:
                assert req.limit_price is not None
                if self._fills_immediately(req, last, req.limit_price):
                    self._record_fill(
                        broker_order_id,
                        req.qty,
                        req.limit_price,
                    )
                    if req.side == Side.BUY:
                        self._apply_internal_buy(
                            req.symbol,
                            req.qty,
                            req.limit_price,
                        )
                    else:
                        self._apply_internal_sell(req.symbol, req.qty, req.limit_price)
                    self._orders[broker_order_id] = OrderStatus(
                        broker_order_id=broker_order_id,
                        status="filled",
                        filled_qty=req.qty,
                        avg_px=req.limit_price,
                    )
        return self._orders[broker_order_id]

    # ── Positions / Cash ────────────────────────────────────────────────

    def positions(self) -> list[BrokerPosition]:
        return [
            BrokerPosition(symbol=sym, qty=qty, avg_cost=cost)
            for sym, (qty, cost) in self._positions.items()
            if qty > 0
        ]

    def cash(self) -> float:
        return self._cash

    # ── 内部 helper ────────────────────────────────────────────────────

    def _new_order_id(self) -> str:
        return f"fake-ord-{next(self._id_seq)}"

    def _record_fill(self, broker_order_id: str, qty: int, px: float) -> None:
        self._fills.append((broker_order_id, int(qty), float(px)))

    def _fills_immediately(
        self, req: PlaceOrderRequest, last: float, price: float
    ) -> bool:
        """注文が即時に全数量約定するかを判定する。

        - LIMIT BUY: ``price >= last`` で約定
        - LIMIT SELL: ``price <= last`` で約定
        - MARKETISH: 常に約定（slippage 適用済み price で即時）

        BUY の現金不足はここで検出し ``InsufficientCashError`` を投げる。
        SELL の建玉不足はここで検出し ``OversellBrokerError`` を投げる。
        """
        from trade_core.domain.symbols import normalize_symbol

        sym = normalize_symbol(req.symbol)

        if req.order_style == OrderStyle.MARKETISH:
            # 資金 / 建玉チェック
            if req.side == Side.BUY:
                cost = req.qty * price
                if cost > self._cash:
                    raise InsufficientCashError(
                        f"Insufficient cash for BUY {sym}: "
                        f"need {cost:.2f}, have {self._cash:.2f}"
                    )
            else:  # SELL
                held = self._positions.get(sym, (0, 0.0))[0]
                if req.qty > held:
                    raise OversellBrokerError(
                        f"Oversell {sym}: held={held}, requested={req.qty}"
                    )
            return True

        # LIMIT
        if req.side == Side.BUY:
            if price >= last:
                cost = req.qty * price
                if cost > self._cash:
                    raise InsufficientCashError(
                        f"Insufficient cash for LIMIT BUY {sym}: "
                        f"need {cost:.2f}, have {self._cash:.2f}"
                    )
                return True
            return False

        # LIMIT SELL
        if price <= last:
            held = self._positions.get(sym, (0, 0.0))[0]
            if req.qty > held:
                raise OversellBrokerError(
                    f"Oversell {sym}: held={held}, requested={req.qty}"
                )
            return True
        return False

    def _apply_internal_buy(self, symbol: str, qty: int, px: float) -> None:
        if symbol in self._positions:
            old_qty, old_avg = self._positions[symbol]
            new_qty = old_qty + qty
            new_avg = (old_qty * old_avg + qty * px) / new_qty
            self._positions[symbol] = (new_qty, new_avg)
        else:
            self._positions[symbol] = (qty, px)
        self._cash -= qty * px

    def _apply_internal_sell(self, symbol: str, qty: int, px: float) -> None:
        old_qty, old_avg = self._positions[symbol]
        new_qty = old_qty - qty
        if new_qty == 0:
            del self._positions[symbol]
        else:
            self._positions[symbol] = (new_qty, old_avg)
        self._cash += qty * px


__all__ = ["FakeBroker"]
