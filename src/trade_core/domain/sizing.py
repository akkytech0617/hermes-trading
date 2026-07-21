"""BUY サイジング — I/O を持たない純粋関数。

設計書 C5.4 の式を実装する:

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
    """1 回の取引で可能な最大 BUY 数量を計算する。

    結果は以下の小さい方となる:
    - **リスク制限**: 最悪ケースの損失（-hard_dd）がポートフォリオ価値の
      ``one_trade_cap`` を超えない数量。
    - **現金制限**: ``cash * capital_share`` で購入可能な数量。

    Parameters
    ----------
    portfolio_value:
        ポートフォリオ総額（現金 + 建玉）。
    cash:
        利用可能な現金。
    entry_price:
        1 株あたりの想定エントリー（指値）価格。
    one_trade_cap:
        1 取引あたりのポートフォリオ価値に対する最大リスク比率（デフォルト 5%）。
    hard_dd:
        サイジングに使用する想定最悪ドローダウン比率（デフォルト 10%）。
    capital_share:
        このポリシーに割り当てられる現金の割合（デフォルト 1.0 = 全額）。

    Returns
    -------
    int
        最大の整株数量（負にはならない）。
    """
    if entry_price <= 0 or portfolio_value <= 0 or hard_dd <= 0:
        return 0

    max_loss_cash = portfolio_value * one_trade_cap
    qty_by_risk = math.floor(max_loss_cash / (entry_price * hard_dd))

    cash_available = cash * capital_share
    qty_by_cash = math.floor(cash_available / entry_price)

    return max(0, min(qty_by_risk, qty_by_cash))
