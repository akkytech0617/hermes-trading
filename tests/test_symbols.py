"""domain/symbols.py のテスト：銘柄コード正規化。

全てのテストは純粋で、DB・ネットワークを使用しない。
"""

from __future__ import annotations

import pytest

from trade_core.domain.symbols import normalize_symbol, ticker_root


class TestNormalizeSymbol:
    def test_bare_ticker_gets_prefix(self):
        """プレフィックスなし → US. 付きに正規化される。"""
        assert normalize_symbol("AAPL") == "US.AAPL"

    def test_already_prefixed_idempotent(self):
        """既に US. 付きの場合はそのまま返す（冪等）。"""
        assert normalize_symbol("US.AAPL") == "US.AAPL"

    def test_lowercase_uppercased(self):
        """小文字は大文字に変換される。"""
        assert normalize_symbol("aapl") == "US.AAPL"

    def test_mixed_case_uppercased(self):
        """大文字小文字混在は大文字に変換される。"""
        assert normalize_symbol("AaPl") == "US.AAPL"

    def test_whitespace_stripped(self):
        """前後の空白は除去される。"""
        assert normalize_symbol("  AAPL  ") == "US.AAPL"

    def test_whitespace_with_prefix_stripped(self):
        """プレフィックス付きの前後空白も除去される。"""
        assert normalize_symbol("  us.aapl  ") == "US.AAPL"

    def test_empty_string_raises(self):
        """空文字は ValueError。"""
        with pytest.raises(ValueError, match="empty"):
            normalize_symbol("")

    def test_whitespace_only_raises(self):
        """空白のみは ValueError。"""
        with pytest.raises(ValueError, match="empty"):
            normalize_symbol("   ")

    def test_us_prefix_only_raises(self):
        """'US.' 単体は ValueError。"""
        with pytest.raises(ValueError, match="ticker"):
            normalize_symbol("US.")

    def test_non_us_market_prefix_raises(self):
        """US. 以外の市場プレフィックスは ValueError。"""
        with pytest.raises(ValueError, match="unsupported market"):
            normalize_symbol("HK.00700")

    def test_non_us_prefix_lowercase_raises(self):
        """小文字の非 US プレフィックスも ValueError。"""
        with pytest.raises(ValueError, match="unsupported market"):
            normalize_symbol("hk.00700")


class TestTickerRoot:
    def test_strips_us_prefix(self):
        """US. プレフィックスを除去したティッカーを返す。"""
        assert ticker_root("US.AAPL") == "AAPL"

    def test_no_prefix_returns_as_is(self):
        """プレフィックスなしの場合はそのまま返す。"""
        assert ticker_root("AAPL") == "AAPL"

    def test_empty_string(self):
        """空文字の場合は空文字を返す。"""
        assert ticker_root("") == ""
