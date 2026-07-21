"""インテント、ポートフォリオスナップショット、安全判定のための純粋ドメイン型。

ここにある型はすべて不変で、I/O 依存を持たない。
SQLite ledger スキーマのフィールドを反映しつつ、純粋関数によるルール評価のために Python 内で保持される。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

# ── 文字列 Enum（DB 文字列との直接比較用に str をミックスイン） ────────────────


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


# ── 優先度定数（値が小さいほど緊急度が高い） ─────────────────────────────

P0_FORCED_SELL = 0  # -10% ドローダウン
P1_MANUAL_CLOSE = 1  # 人為的強制決済
P2_NORMAL_SELL = 2  # 通常 SELL
P3_BUY = 3  # 通常 BUY


# ── 不変 dataclass ───────────────────────────────────────────────────


@dataclass(frozen=True)
class Intent:
    """純粋ドメイン表現（intents テーブルの主要フィールドを反映）。"""

    intent_id: str
    trade_date: str
    symbol: str
    side: str
    qty: int
    priority: int = P3_BUY
    status: str = IntentStatus.PENDING
    order_style: str = OrderStyle.LIMIT
    limit_price: float | None = None
    reason_code: str = ""
    policy_id: str | None = None
    policy_version: int | None = None


@dataclass(frozen=True)
class PortfolioSnapshot:
    """純粋ルール評価用の不変ポートフォリオ状態。

    Parameters
    ----------
    positions:
        symbol -> 建玉数量 のマッピング（現在保有中の建玉のみ）。
    cash:
        利用可能な現金。
    portfolio_value:
        ポートフォリオ総額（現金 + 建玉の時価）。
    max_positions:
        同時に建てられる建玉数の上限（デフォルト 3）。
    """

    positions: dict[str, int]
    cash: float = 0.0
    portfolio_value: float = 0.0
    max_positions: int = 3


@dataclass(frozen=True)
class Allow:
    """全ての安全チェックを通過したインテント。"""


@dataclass(frozen=True)
class Deny:
    """安全プリチェックによって拒否されたインテント。"""

    reason: str


SafetyDecision = Allow | Deny
