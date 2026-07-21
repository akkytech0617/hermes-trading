"""安全ルール — 強制決済とインテントプリチェックの純粋関数。

これらの関数は I/O を一切持たない。インテントキューとブローカー間の決定論的な
ガード層として動作する（設計 D10）。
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
from trade_core.domain.symbols import ticker_root

# ホットパスでの毎回の割り当てを避けるためのモジュールレベル定数
_NO_BLOCKLIST: frozenset[str] = frozenset()
_VALID_SIDES: frozenset[str] = frozenset({Side.BUY, Side.SELL})


def _is_int_like(v: object) -> bool:
    """値が int 互換かを判定する。bool は明示的に除外する。

    ``True`` は ``isinstance(True, int)`` で True になるため、
    Python の bool は int として扱わない。
    """
    return isinstance(v, int) and not isinstance(v, bool)


def should_force_close(
    avg_cost: float,
    last_price: float,
    threshold_pct: float = -10.0,
) -> bool:
    """PnL% が強制決済の下限を割り込んだ場合に True を返す。

    Parameters
    ----------
    avg_cost:
        1 株あたりの建玉平均取得価額。
    last_price:
        最新の市場価格。
    threshold_pct:
        PnL パーセントの閾値（負値、デフォルト -10.0）。

    Returns
    -------
    bool
        ``pnl_pct <= threshold_pct`` の場合 True。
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
    """インテントを全てのハード安全ルールに対して評価する（純粋、I/O なし）。

    チェックは短絡順に評価される:

    1. ``qty <= 0`` -> Deny
    2. Side が BUY/SELL 以外 -> Deny
    3. Symbol がブロックリストに含まれる -> Deny
    4. SELL: 未保有または超過売り -> Deny
    5. BUY: 建玉数が max_positions 以上で新規銘柄 -> Deny
    6. 全て通過 -> Allow

    Parameters
    ----------
    intent:
        評価対象のインテント。
    portfolio:
        現在のポートフォリオスナップショット（建玉、現金、制限）。
    blocklist:
        ブロック対象の銘柄ルート集合（例 ``{"SPY", "TQQQ"}``）。
        比較時は ``ticker_root`` で ``"US."`` プレフィックスを取り除いて判定する。

    Returns
    -------
    Allow | Deny
        全チェックを通過すれば Allow、それ以外は理由付きで Deny。
    """
    blocklist = blocklist if blocklist is not None else _NO_BLOCKLIST

    # 1. qty は正の整数である必要がある（bool は拒否）
    if not _is_int_like(intent.qty):
        return Deny(f"qty must be an integer, got {intent.qty!r}")
    if intent.qty <= 0:
        return Deny(f"qty must be positive, got {intent.qty}")

    # 2. side は有効である必要がある
    if intent.side not in _VALID_SIDES:
        return Deny(f"unknown side: {intent.side}")

    # 3. ブロックリスト判定（ticker_root で "US." プレフィックスを除去して比較）
    if blocklist:
        ticker = ticker_root(intent.symbol)
        if ticker in blocklist:
            return Deny(f"symbol {intent.symbol} is blocklisted")

    # 4. SELL ルール
    if intent.side == Side.SELL:
        held = portfolio.positions.get(intent.symbol, 0)
        if held <= 0:
            return Deny(f"cannot SELL {intent.symbol}: no open position")
        if intent.qty > held:
            return Deny(f"oversell: {intent.symbol} held={held}, SELL qty={intent.qty}")

    # 5. BUY 建玉数制限ルール（elif: side は既に BUY/SELL として検証済み）
    elif intent.side == Side.BUY:
        already_held = intent.symbol in portfolio.positions
        if not already_held:
            open_count = len(portfolio.positions)
            if open_count >= portfolio.max_positions:
                return Deny(
                    f"max_positions reached ({portfolio.max_positions}), "
                    f"cannot open new position in {intent.symbol}"
                )

    # 6. 全チェック通過
    return Allow()
