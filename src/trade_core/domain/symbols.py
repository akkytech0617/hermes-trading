"""銘柄コード正規化 — 純粋関数。

システム内部では銘柄コードを常に ``US.<TICKER>`` 形式で扱う。
全ての入力境界（CLI、Hermes write、Broker 受信、Repository 書込）で
``normalize_symbol`` を通すことで、表記揺れによる建玉重複や
ブロックリスト回避を防ぐ。
"""

from __future__ import annotations

_US_PREFIX = "US."


def normalize_symbol(symbol: str) -> str:
    """銘柄コードを内部正規形 ``US.<TICKER>`` に変換する。

    空白を除去し、大文字化し、``US.`` プレフィックスがなければ付与する。
    既に ``US.`` 付きの場合はそのまま返す（冪等）。

    Parameters
    ----------
    symbol:
        入力銘柄コード。``"AAPL"``、``"US.AAPL"``、``" aapl "`` 等を受け付ける。

    Returns
    -------
    str
        正規化済み銘柄コード（例: ``"US.AAPL"``）。

    Raises
    ------
    ValueError
        空文字、または ``US.`` 以外の市場プレフィックス（例: ``HK.00700``）
        の場合。
    """
    s = symbol.strip().upper()
    if not s:
        raise ValueError("symbol must not be empty")
    if "." in s and not s.startswith(_US_PREFIX):
        raise ValueError(
            f"unsupported market prefix in symbol {symbol!r}; "
            f"only '{_US_PREFIX}' is allowed"
        )
    if not s.startswith(_US_PREFIX):
        s = f"{_US_PREFIX}{s}"
    # プレフィックス直後が空（"US." 単体）は拒否
    if s == _US_PREFIX:
        raise ValueError("symbol must have a ticker after 'US.'")
    return s


def ticker_root(symbol: str) -> str:
    """正規化済み symbol から ``US.`` プレフィックスを除去したティッカーを返す。

    ブロックリスト比較専用。ブロックリストは bare ticker
    （例: ``SPY``、``QQQ``）で定義されるため、比較時に strip する。

    Parameters
    ----------
    symbol:
        正規化済み銘柄コード（``normalize_symbol`` 通過後を想定）。

    Returns
    -------
    str
        ``US.`` を除去したティッカー（例: ``"AAPL"``）。
    """
    return symbol.removeprefix(_US_PREFIX)
