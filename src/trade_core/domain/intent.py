"""Pure domain types for intents, portfolio snapshots, and safety decisions.

All types here are immutable and have no I/O dependencies.
They mirror the SQLite ledger schema fields but live in Python for
pure-function rule evaluation.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


# ── String enums (str-mixin for direct DB string comparison) ────────────────

class Side(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class IntentStatus(str, Enum):
    PENDING = "pending"
    SUBMITTED = "submitted"
    FILLED = "filled"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class OrderStyle(str, Enum):
    LIMIT = "LIMIT"
    MARKETISH = "MARKETISH"
    MARKET = "MARKET"


# ── Priority constants (lower = higher urgency) ─────────────────────────────

P0_FORCED_SELL = 0       # -10% drawdown
P1_MANUAL_CLOSE = 1      # human force-close
P2_NORMAL_SELL = 2       # regular SELL
P3_BUY = 3               # regular BUY


# ── Immutable dataclasses ───────────────────────────────────────────────────

@dataclass(frozen=True)
class Intent:
    """Pure domain representation (mirrors intents table key fields)."""

    intent_id: str
    trade_date: str
    symbol: str
    side: str
    qty: float
    priority: int = P3_BUY
    status: str = IntentStatus.PENDING
    order_style: str = OrderStyle.LIMIT
    limit_price: float | None = None
    reason_code: str = ""
    policy_id: str | None = None


@dataclass(frozen=True)
class PortfolioSnapshot:
    """Immutable portfolio state for pure-rule evaluation.

    Parameters
    ----------
    positions:
        Mapping of symbol -> open qty (only currently open positions).
    cash:
        Available cash.
    portfolio_value:
        Total portfolio value (cash + positions market value).
    max_positions:
        Hard limit on concurrent open positions (default 3).
    """

    positions: dict[str, float]
    cash: float = 0.0
    portfolio_value: float = 0.0
    max_positions: int = 3


@dataclass(frozen=True)
class Allow:
    """Intent passed all safety checks."""


@dataclass(frozen=True)
class Deny:
    """Intent rejected by safety precheck."""

    reason: str


SafetyDecision = Allow | Deny
