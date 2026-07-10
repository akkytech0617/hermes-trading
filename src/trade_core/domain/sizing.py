"""BUY sizing — pure function with no I/O.

Implements the formula from design doc C5.4:

    max_loss_cash = portfolio_value * one_trade_cap
    qty_by_risk   = floor(max_loss_cash / (entry_price * hard_dd))
    qty_by_cash   = floor(cash * capital_share / entry_price)
    result        = max(0, min(qty_by_risk, qty_by_cash))
"""

from __future__ import annotations

import math


def max_qty_for_buy(
    portfolio_value: float,
    cash: float,
    entry_price: float,
    one_trade_cap: float = 0.05,
    hard_dd: float = 0.10,
    capital_share: float = 1.0,
) -> int:
    """Calculate the maximum BUY quantity for a single trade.

    The result is the lesser of:
    - **Risk limit**: quantity whose worst-case loss (at -hard_dd) stays
      within ``one_trade_cap`` of portfolio value.
    - **Cash limit**: quantity affordable with ``cash * capital_share``.

    Parameters
    ----------
    portfolio_value:
        Total portfolio value (cash + positions).
    cash:
        Available cash.
    entry_price:
        Planned entry (limit) price per share.
    one_trade_cap:
        Maximum fraction of portfolio value at risk per trade (default 5%).
    hard_dd:
        Assumed worst-case drawdown fraction used for sizing (default 10%).
    capital_share:
        Fraction of cash allocated to this policy (default 1.0 = all).

    Returns
    -------
    int
        Maximum whole-share quantity (never negative).
    """
    if entry_price <= 0 or portfolio_value <= 0 or hard_dd <= 0:
        return 0

    max_loss_cash = portfolio_value * one_trade_cap
    qty_by_risk = math.floor(max_loss_cash / (entry_price * hard_dd))

    cash_available = cash * capital_share
    qty_by_cash = math.floor(cash_available / entry_price)

    return max(0, min(qty_by_risk, qty_by_cash))
