"""Runtime Safety scan。"""

from __future__ import annotations

from uuid import uuid4

from trade_core.broker import Quote
from trade_core.domain import P0_FORCED_SELL, OrderStyle, Side, should_force_close
from trade_core.ledger.repository import LedgerRepository


def enqueue_forced_sells(
    repo: LedgerRepository,
    quotes: dict[str, Quote],
    trade_date: str,
    threshold_pct: float,
) -> int:
    """ドローダウン閾値を超えた Position に P0 SELL Intent を作る。"""
    created = 0
    for position in repo.get_open_positions():
        symbol = str(position["symbol"])
        quote = quotes.get(symbol)
        if quote is None or quote.invalid or quote.last <= 0:
            continue
        if not should_force_close(
            float(position["avg_cost"]),
            quote.last,
            threshold_pct=threshold_pct,
        ):
            continue
        if repo.has_active_sell_intent(symbol):
            continue
        repo.insert_intent(
            intent_id=f"forced-{uuid4()}",
            trade_date=trade_date,
            symbol=symbol,
            side=Side.SELL,
            qty=int(position["qty"]),
            priority=P0_FORCED_SELL,
            order_style=OrderStyle.MARKETISH,
            reason_code="forced_drawdown",
            reason_text=(
                f"avg_cost={float(position['avg_cost']):.4f}, "
                f"last={quote.last:.4f}, threshold_pct={threshold_pct:.4f}"
            ),
            policy_id=position["policy_id"],
            policy_version=position["policy_version"],
        )
        created += 1
    return created
