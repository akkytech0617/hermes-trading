"""Broker 層のエラークラス階層。

drain での例外マッピングルール（WP5 で使用）:

- ``TransientBrokerError``: 一時的な障害。drain は intent を ``pending`` のまま
  再試行する（次サイクルで submit を試みる）。
- ``FatalBrokerError``: 恒久的な障害。drain は intent を ``rejected`` に遷移する。

具体サブクラス:

- ``OrderRejectedError`` — ブローカーが明示的に拒否（現金不足以外）
- ``InsufficientCashError`` — 現金不足 BUY
- ``UnknownSymbolError`` — ブローカーがティッカーを知らない
- ``OversellBrokerError`` — SELL だが建玉不足（broker 側の最終防御）
- ``MarketClosedError`` — 市場クローズ（Transient として扱う）

WP4 では階層のみ定義し、Fake/OpenD がそれぞれを投げる。
WP5 の drain がこの階層を前提に例外分岐する。
"""

from __future__ import annotations


class BrokerError(Exception):
    """全ブローカー例外の基底クラス。"""


class TransientBrokerError(BrokerError):
    """一時的な障害。再試行可能（timeout, 接続断, レートリミット等）。"""


class FatalBrokerError(BrokerError):
    """恒久的な障害。再試行しない（認証失敗, 設定不正, 不正シンボル等）。"""


class OrderRejectedError(FatalBrokerError):
    """ブローカーが明示的に拒否（理由付き）。"""


class InsufficientCashError(FatalBrokerError):
    """現金不足による BUY 拒否。"""


class UnknownSymbolError(FatalBrokerError):
    """ブローカーがそのティッカーを扱えない。"""


class OversellBrokerError(FatalBrokerError):
    """SELL だがブローカー側で建玉不足（DB 上の precheck で抜け落ちた場合のみ）。"""


class MarketClosedError(TransientBrokerError):
    """市場が現在閉まっている。セッション再開後に再試行可能。"""


__all__ = [
    "BrokerError",
    "FatalBrokerError",
    "InsufficientCashError",
    "MarketClosedError",
    "OrderRejectedError",
    "OversellBrokerError",
    "TransientBrokerError",
    "UnknownSymbolError",
]
