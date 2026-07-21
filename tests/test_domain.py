"""ドメイン純粋関数（安全ルールとサイジング）のテスト。

playbook S1-S7 と境界・エッジケースをカバーする。
すべてのテストは純粋で、ブローカー・DB・ネットワークを使用しない。
"""

from trade_core.domain.intent import (
    Allow,
    Deny,
    Intent,
    PortfolioSnapshot,
)
from trade_core.domain.safety_rules import (
    precheck_intent,
    should_force_close,
)
from trade_core.domain.sizing import max_qty_for_buy

# ── ヘルパー ─────────────────────────────────────────────────────────────────


def _buy(symbol: str = "US.AAPL", qty: int = 1, **kw) -> Intent:
    return Intent(
        intent_id="test-1",
        trade_date="2026-07-08",
        symbol=symbol,
        side="BUY",
        qty=qty,
        **kw,
    )


def _sell(symbol: str = "US.AAPL", qty: int = 1, **kw) -> Intent:
    return Intent(
        intent_id="test-1",
        trade_date="2026-07-08",
        symbol=symbol,
        side="SELL",
        qty=qty,
        **kw,
    )


def _portfolio(positions=None, **kw) -> PortfolioSnapshot:
    return PortfolioSnapshot(positions=positions or {}, **kw)


# ── S1 / S2: should_force_close ─────────────────────────────────────────────


class TestShouldForceClose:
    def test_s1_exactly_minus_10_force(self):
        """S1: avg_cost=100, last=90 → pnl=-10.0% → 強制決済 True。"""
        assert should_force_close(100, 90) is True

    def test_s2_just_above_threshold_no_force(self):
        """S2: avg_cost=100, last=90.01 → pnl=-9.99% → 強制決済 False。"""
        assert should_force_close(100, 90.01) is False

    def test_just_below_threshold_force(self):
        """境界: avg_cost=100, last=89.99 → pnl=-10.01% → 強制決済 True。"""
        assert should_force_close(100, 89.99) is True

    def test_zero_avg_cost_returns_false(self):
        """avg_cost=0 → ゼロ除算を避けて False を返す。"""
        assert should_force_close(0, 50) is False

    def test_last_price_zero_force_true(self):
        """last=0 → pnl=-100% → 強制決済 True。"""
        assert should_force_close(100, 0) is True

    def test_custom_threshold(self):
        """カスタム閾値 -5% が動作する。"""
        assert should_force_close(100, 95, threshold_pct=-5.0) is True
        assert should_force_close(100, 96, threshold_pct=-5.0) is False

    def test_positive_pnl_no_force(self):
        """含み益の場合は強制決済しない。"""
        assert should_force_close(100, 110) is False

    def test_breakeven_no_force(self):
        """損益分岐点では強制決済しない。"""
        assert should_force_close(100, 100) is False


# ── S5: max_qty_for_buy ─────────────────────────────────────────────────────


class TestMaxQtyForBuy:
    def test_s5_standard_case(self):
        """S5: portfolio=1M, cash=1M, entry=5000 → 100 株。

        max_loss = 1M * 0.05 = 50,000
        qty_risk = floor(50000 / (5000 * 0.10)) = floor(100) = 100
        qty_cash = floor(1M / 5000) = 200
        result = min(100, 200) = 100
        """
        assert max_qty_for_buy(1_000_000, 1_000_000, 5000) == 100

    def test_capital_share_clamps_cash(self):
        """capital_share=0.33 は使用可能現金を削減する。

        qty_cash = floor(1M * 0.33 / 5000) = floor(66) = 66
        qty_risk = 100
        result = min(100, 66) = 66
        """
        assert max_qty_for_buy(1_000_000, 1_000_000, 5000, capital_share=0.33) == 66

    def test_cash_is_limiting_factor(self):
        """現金が少ない場合、qty は現金で制限される。

        qty_risk = floor(1M * 0.05 / (1000 * 0.10)) = 500
        qty_cash = floor(10000 / 1000) = 10
        result = min(500, 10) = 10
        """
        assert max_qty_for_buy(1_000_000, 10_000, 1000) == 10

    def test_entry_price_zero_returns_zero(self):
        """entry_price=0 → 0（ゼロ除算を回避）。"""
        assert max_qty_for_buy(1_000_000, 1_000_000, 0) == 0

    def test_portfolio_value_zero_returns_zero(self):
        """portfolio_value=0 → 0。"""
        assert max_qty_for_buy(0, 1_000_000, 100) == 0

    def test_result_never_negative(self):
        """現金がゼロでも結果は 0 となり、負数にならない。"""
        assert max_qty_for_buy(1_000_000, 0, 100) == 0

    def test_negative_cash_returns_zero(self):
        """負の現金で負数 qty を生み出さない。"""
        assert max_qty_for_buy(1_000_000, -1000, 100) == 0

    def test_hard_dd_zero_returns_zero(self):
        """hard_dd=0 → 0（ゼロ除算を回避）。"""
        assert max_qty_for_buy(1_000_000, 1_000_000, 100, hard_dd=0) == 0

    def test_fractional_cash_floored(self):
        """現金が割り切れない場合は切り捨てる。"""
        # qty_cash = floor(9999 / 100) = 99
        assert max_qty_for_buy(1_000_000, 9999, 100) == 99


# ── S3: max_positions BUY deny ──────────────────────────────────────────────


class TestPrecheckBuyLimits:
    def test_s3_buy_at_max_positions_deny(self):
        """S3: positions==3 の状態で新規 BUY → Deny。"""
        intent = _buy("US.NEW")
        pf = _portfolio(
            positions={"US.A": 1, "US.B": 1, "US.C": 1},
        )
        result = precheck_intent(intent, pf)
        assert isinstance(result, Deny)
        assert "max_positions" in result.reason

    def test_buy_existing_symbol_at_max_allow(self):
        """上限時でも既存ポジションへの追加は許可される。"""
        intent = _buy("US.A")
        pf = _portfolio(
            positions={"US.A": 1, "US.B": 1, "US.C": 1},
        )
        assert isinstance(precheck_intent(intent, pf), Allow)

    def test_buy_new_symbol_below_max_allow(self):
        """positions < max の新規 BUY → Allow。"""
        intent = _buy("US.NEW")
        pf = _portfolio(positions={"US.A": 1, "US.B": 1})
        assert isinstance(precheck_intent(intent, pf), Allow)

    def test_custom_max_positions(self):
        """カスタム max_positions を尊重する。"""
        intent = _buy("US.C")
        pf = _portfolio(positions={"US.A": 1, "US.B": 1}, max_positions=2)
        assert isinstance(precheck_intent(intent, pf), Deny)


# ── S4: SELL not held / oversell ────────────────────────────────────────────


class TestPrecheckSellRules:
    def test_s4_sell_not_held_deny(self):
        """S4: ポジションにない銘柄の SELL → Deny。"""
        intent = _sell("US.NOTHELD")
        pf = _portfolio(positions={"US.A": 1})
        result = precheck_intent(intent, pf)
        assert isinstance(result, Deny)
        assert "no open position" in result.reason

    def test_sell_oversell_deny(self):
        """オーバーセル（qty > 保有量）→ Deny。"""
        intent = _sell("US.A", qty=5)
        pf = _portfolio(positions={"US.A": 1})
        result = precheck_intent(intent, pf)
        assert isinstance(result, Deny)
        assert "oversell" in result.reason

    def test_sell_exact_held_qty_allow(self):
        """保有量ちょうどの SELL → Allow。"""
        intent = _sell("US.A", qty=1)
        pf = _portfolio(positions={"US.A": 1})
        assert isinstance(precheck_intent(intent, pf), Allow)

    def test_sell_partial_allow(self):
        """保有量より少ない SELL → Allow。"""
        intent = _sell("US.A", qty=1)
        pf = _portfolio(positions={"US.A": 2})
        assert isinstance(precheck_intent(intent, pf), Allow)


# ── S6: blocklist ───────────────────────────────────────────────────────────


class TestPrecheckBlocklist:
    def test_s6_blocklist_buy_deny(self):
        """S6: ブロックリスト銘柄の BUY → Deny。"""
        intent = _buy("US.SPY")
        pf = _portfolio()
        result = precheck_intent(intent, pf, blocklist={"SPY", "QQQ"})
        assert isinstance(result, Deny)
        assert "blocklisted" in result.reason

    def test_blocklist_sell_deny(self):
        """ブロックリスト銘柄の SELL（保有量ありでも）→ Deny。"""
        intent = _sell("US.TQQQ")
        pf = _portfolio(positions={"US.TQQQ": 1})
        result = precheck_intent(intent, pf, blocklist={"TQQQ"})
        assert isinstance(result, Deny)

    def test_blocklist_without_prefix(self):
        """'US.' プレフィックスなし銘柄もブロックリストと照合される。"""
        intent = _buy("SPY")
        pf = _portfolio()
        result = precheck_intent(intent, pf, blocklist={"SPY"})
        assert isinstance(result, Deny)

    def test_non_blocklisted_passes(self):
        """ブロックリストにない銘柄はブロックされない。"""
        intent = _buy("US.AAPL")
        pf = _portfolio()
        result = precheck_intent(intent, pf, blocklist={"SPY", "QQQ"})
        assert isinstance(result, Allow)


# ── S7: SELL notional not size-limited ──────────────────────────────────────


class TestPrecheckSellNotional:
    def test_s7_large_sell_held_allow(self):
        """S7: 保有ポジションの大口 SELL → Allow（サイズ制限なし）。"""
        intent = _sell("US.A", qty=1_000_000)
        pf = _portfolio(positions={"US.A": 1_000_000})
        assert isinstance(precheck_intent(intent, pf), Allow)


# ── エッジケース ──────────────────────────────────────────────────────────────


class TestPrecheckEdgeCases:
    def test_qty_zero_deny(self):
        """qty=0 → Deny。"""
        intent = _buy(qty=0)
        assert isinstance(precheck_intent(intent, _portfolio()), Deny)

    def test_qty_negative_deny(self):
        """qty=-1 → Deny。"""
        intent = _buy(qty=-1)
        assert isinstance(precheck_intent(intent, _portfolio()), Deny)

    def test_qty_fractional_deny(self):
        """端数 qty（float）→ Deny。"""
        intent = Intent(
            intent_id="x",
            trade_date="2026-07-08",
            symbol="US.A",
            side="BUY",
            qty=0.5,  # type: ignore[arg-type]
        )
        result = precheck_intent(intent, _portfolio())
        assert isinstance(result, Deny)
        assert "integer" in result.reason

    def test_qty_bool_deny(self):
        """bool qty（True=1）→ Deny。"""
        intent = Intent(
            intent_id="x",
            trade_date="2026-07-08",
            symbol="US.A",
            side="BUY",
            qty=True,  # type: ignore[arg-type]
        )
        result = precheck_intent(intent, _portfolio())
        assert isinstance(result, Deny)
        assert "integer" in result.reason

    def test_unknown_side_deny(self):
        """不明な side → Deny。"""
        intent = Intent(
            intent_id="x",
            trade_date="2026-07-08",
            symbol="US.A",
            side="SHORT",
            qty=1,
        )
        assert isinstance(precheck_intent(intent, _portfolio()), Deny)

    def test_normal_buy_allow_smoke(self):
        """スモークテスト：基本的な有効な BUY は通過する。"""
        intent = _buy("US.AAPL", qty=10)
        pf = _portfolio(cash=100_000, portfolio_value=100_000)
        assert isinstance(precheck_intent(intent, pf), Allow)

    def test_empty_portfolio_buy_allow(self):
        """空のポートフォリオでの最初の BUY → Allow。"""
        intent = _buy("US.FIRST", qty=1)
        assert isinstance(precheck_intent(intent, _portfolio()), Allow)

    def test_no_blocklist_passed(self):
        """blocklist=None でもクラッシュしない。"""
        intent = _buy("US.AAPL", qty=1)
        assert isinstance(precheck_intent(intent, _portfolio()), Allow)
