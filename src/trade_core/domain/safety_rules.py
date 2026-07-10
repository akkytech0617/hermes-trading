"""Safety rules — pure functions for force-close and intent precheck.

These functions have zero I/O.  They are the deterministic guard layer
that sits between the Intent Queue and the Broker (design D10).
"""

from __future__ import annotations

from trade_core.domain.intent import (
    Allow,
    Deny,
    Intent,
    PortfolioSnapshot,
    SafetyDecision,
    Side,
)

# Module-level constants to avoid per-call allocation on hot path
_NO_BLOCKLIST: frozenset[str] = frozenset()
_VALID_SIDES: frozenset[str] = frozenset({Side.BUY, Side.SELL})


def should_force_close(
    avg_cost: float,
    last_price: float,
    threshold_pct: float = -10.0,
) -> bool:
    """Return True if PnL% has breached the force-close floor.

    Parameters
    ----------
    avg_cost:
        Position average cost per share.
    last_price:
        Latest market price.
    threshold_pct:
        PnL percentage threshold (negative, default -10.0).

    Returns
    -------
    bool
        True if ``pnl_pct <= threshold_pct``.
    """
    if avg_cost <= 0:
        return False
    pnl_pct = (last_price - avg_cost) / avg_cost * 100
    return pnl_pct <= threshold_pct


def precheck_intent(
    intent: Intent,
    portfolio: PortfolioSnapshot,
    blocklist: set[str] | None = None,
) -> SafetyDecision:
    """Evaluate an intent against all hard safety rules (pure, no I/O).

    Checks are evaluated in short-circuit order:

    1. ``qty <= 0`` -> Deny
    2. Side not BUY/SELL -> Deny
    3. Symbol in blocklist -> Deny
    4. SELL: not held or oversell -> Deny
    5. BUY: new symbol when positions >= max_positions -> Deny
    6. All passed -> Allow

    Parameters
    ----------
    intent:
        The intent to evaluate.
    portfolio:
        Current portfolio snapshot (positions, cash, limits).
    blocklist:
        Set of blocked ticker roots (e.g. ``{"SPY", "TQQQ"}``).
        Symbols are compared by stripping any ``"US."`` prefix.

    Returns
    -------
    Allow | Deny
        Allow if the intent passes all checks, Deny with reason otherwise.
    """
    blocklist = blocklist if blocklist is not None else _NO_BLOCKLIST

    # 1. qty must be positive
    if intent.qty <= 0:
        return Deny(f"qty must be positive, got {intent.qty}")

    # 2. side must be valid
    if intent.side not in _VALID_SIDES:
        return Deny(f"unknown side: {intent.side}")

    # 3. blocklist check (strip "US." prefix for comparison)
    if blocklist:
        ticker = intent.symbol.removeprefix("US.")
        if ticker in blocklist:
            return Deny(f"symbol {intent.symbol} is blocklisted")

    # 4. SELL rules
    if intent.side == Side.SELL:
        held = portfolio.positions.get(intent.symbol, 0.0)
        if held <= 0:
            return Deny(f"cannot SELL {intent.symbol}: no open position")
        if intent.qty > held:
            return Deny(
                f"oversell: {intent.symbol} held={held}, "
                f"SELL qty={intent.qty}"
            )

    # 5. BUY position-limit rule (elif: side already validated as BUY or SELL)
    elif intent.side == Side.BUY:
        already_held = intent.symbol in portfolio.positions
        if not already_held:
            open_count = len(portfolio.positions)
            if open_count >= portfolio.max_positions:
                return Deny(
                    f"max_positions reached ({portfolio.max_positions}), "
                    f"cannot open new position in {intent.symbol}"
                )

    # 6. All checks passed
    return Allow()
