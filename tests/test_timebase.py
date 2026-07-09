"""Tests for util/timebase.py: trade_date, session_window, holidays, market status.

Covers playbook T1-T5 plus boundary and edge cases.
"""

from datetime import datetime

import pytest

from trade_core.config import load_holidays
from trade_core.util.timebase import (
    JST,
    MarketStatus,
    current_trade_date,
    get_market_status,
    is_holiday,
    is_us_equity_session_open,
    now_jst,
    session_window,
)


# ── Helpers ──────────────────────────────────────────────────────────────────

def _jst(year, month, day, hour, minute=0):
    """Create a JST-aware datetime."""
    return datetime(year, month, day, hour, minute, tzinfo=JST)


# ── current_trade_date ───────────────────────────────────────────────────────

def test_t1_evening_session_returns_today():
    """T1: 22:00 JST -> trade_date = calendar today."""
    now = _jst(2026, 7, 8, 22, 0)
    assert current_trade_date(now) == "2026-07-08"


def test_t2_after_midnight_returns_yesterday():
    """T2: 01:30 JST -> trade_date = calendar yesterday."""
    now = _jst(2026, 7, 9, 1, 30)
    assert current_trade_date(now) == "2026-07-08"


def test_t3_outside_session_returns_none():
    """T3: 12:00 JST -> trade_date = None."""
    now = _jst(2026, 7, 9, 12, 0)
    assert current_trade_date(now) is None


def test_t7_boundary_before_session_start():
    """20:59 JST -> trade_date = None (just before session starts)."""
    now = _jst(2026, 7, 8, 20, 59)
    assert current_trade_date(now) is None


def test_t8_boundary_exact_session_start():
    """21:00 JST -> trade_date = today (exact start)."""
    now = _jst(2026, 7, 8, 21, 0)
    assert current_trade_date(now) == "2026-07-08"


def test_t9_boundary_just_before_session_end():
    """05:59 JST -> trade_date = yesterday (just before session ends)."""
    now = _jst(2026, 7, 9, 5, 59)
    assert current_trade_date(now) == "2026-07-08"


def test_t10_boundary_exact_session_end():
    """06:00 JST -> trade_date = None (exact end)."""
    now = _jst(2026, 7, 9, 6, 0)
    assert current_trade_date(now) is None


def test_midnight_returns_yesterday():
    """00:00 JST -> trade_date = yesterday."""
    now = _jst(2026, 7, 9, 0, 0)
    assert current_trade_date(now) == "2026-07-08"


def test_naive_datetime_treated_as_jst():
    """Naive datetime should be treated as JST."""
    naive = datetime(2026, 7, 8, 22, 0)
    assert current_trade_date(naive) == "2026-07-08"


# ── session_window ───────────────────────────────────────────────────────────

def test_t4_session_window_boundaries():
    """T4: session_window('2026-07-08') -> correct start/end."""
    start, end = session_window("2026-07-08")
    assert start == "2026-07-08T21:00:00+09:00"
    assert end == "2026-07-09T06:00:00+09:00"


def test_session_window_month_boundary():
    """session_window spanning month change."""
    start, end = session_window("2026-07-31")
    assert start == "2026-07-31T21:00:00+09:00"
    assert end == "2026-08-01T06:00:00+09:00"


# ── holidays ─────────────────────────────────────────────────────────────────

def test_t5_holiday_detected():
    """T5: 2026-07-03 (Independence Day observed) is a holiday."""
    assert is_holiday("2026-07-03") is True


def test_t11_non_holiday():
    """Non-holiday date returns False."""
    assert is_holiday("2026-07-08") is False


def test_t15_load_holidays_returns_dict():
    """load_holidays returns dict with known entries."""
    holidays = load_holidays()
    assert isinstance(holidays, dict)
    assert "2026-07-03" in holidays
    assert "2026-12-25" in holidays  # Christmas
    assert len(holidays) > 0


def test_is_holiday_with_explicit_dict():
    """is_holiday accepts an explicit holidays dict."""
    custom = {"2026-07-04": "Test Holiday"}
    assert is_holiday("2026-07-04", holidays=custom) is True
    assert is_holiday("2026-07-05", holidays=custom) is False


# ── now_jst ──────────────────────────────────────────────────────────────────

def test_t6_now_jst_timezone():
    """now_jst returns datetime with JST timezone."""
    now = now_jst()
    assert now.tzinfo == JST


# ── is_us_equity_session_open ────────────────────────────────────────────────

def test_t12_weekend_session_closed():
    """Saturday at 22:00 JST -> session not open."""
    now = _jst(2026, 7, 11, 22, 0)  # Saturday evening
    assert is_us_equity_session_open(now) is False


def test_saturday_morning_belongs_to_friday_session():
    """Saturday 01:00 JST -> trade_date is Friday -> session IS open."""
    # 2026-07-10 is Friday; its session spans to 2026-07-11 06:00 JST (Saturday morning)
    now = _jst(2026, 7, 11, 1, 0)  # Saturday morning
    assert is_us_equity_session_open(now) is True


def test_sunday_session_closed():
    """Sunday at any time -> session not open."""
    now = _jst(2026, 7, 12, 22, 0)  # Sunday evening
    assert is_us_equity_session_open(now) is False


def test_t13_holiday_session_closed():
    """Holiday at 22:00 JST -> session not open."""
    # 2026-07-03 is Independence Day observed; session would be 2026-07-02 21:00
    # Let's use Christmas: 2026-12-25 is holiday, session date 2026-12-24
    now = _jst(2026, 12, 24, 22, 0)  # Thursday evening, trade_date=2026-12-24? No...
    # Actually 2026-12-24 22:00 -> trade_date = 2026-12-24, which is NOT a holiday.
    # 2026-12-25 is the holiday. To hit it: 2026-12-25 01:00 -> trade_date=2026-12-24. Hmm.
    # Let's use 2026-01-01 (New Year's Day). Trade_date=2026-01-01 means 2026-01-01 22:00 or 2025-12-31 01:00
    # But our holidays only have 2026. Let's use trade_date=2026-01-01: 2026-01-01 22:00 JST
    now = _jst(2026, 1, 1, 22, 0)  # Thursday evening, trade_date=2026-01-01 (New Year's Day)
    assert is_us_equity_session_open(now) is False


def test_t14_weekday_non_holiday_session_open():
    """Weekday non-holiday at 22:00 JST -> session open."""
    # 2026-07-08 is Wednesday, not a holiday
    now = _jst(2026, 7, 8, 22, 0)
    assert is_us_equity_session_open(now) is True


def test_session_closed_outside_hours():
    """Weekday non-holiday at 12:00 JST -> session not open (outside hours)."""
    now = _jst(2026, 7, 8, 12, 0)
    assert is_us_equity_session_open(now) is False


# ── get_market_status ────────────────────────────────────────────────────────

def test_t16_dst_rth():
    """July (EDT/DST) at 23:00 JST weekday -> RTH."""
    # 2026-07-08 is Wednesday
    now = _jst(2026, 7, 8, 23, 0)
    assert get_market_status(now) == MarketStatus.RTH


def test_t17_std_rth():
    """January (EST/STD) at 00:00 JST weekday -> RTH (post-midnight portion)."""
    # 2026-01-06 is Tuesday (day after Monday session)
    now = _jst(2026, 1, 6, 0, 0)
    assert get_market_status(now) == MarketStatus.RTH


def test_t18_closed_at_noon():
    """Weekday at 12:00 JST -> CLOSED."""
    now = _jst(2026, 7, 8, 12, 0)
    assert get_market_status(now) == MarketStatus.CLOSED


def test_dst_pre_market():
    """July (EDT/DST) at 18:00 JST weekday -> PRE."""
    now = _jst(2026, 7, 8, 18, 0)
    assert get_market_status(now) == MarketStatus.PRE


def test_std_pre_market():
    """January (EST/STD) at 19:00 JST weekday -> PRE."""
    now = _jst(2026, 1, 5, 19, 0)  # Monday
    assert get_market_status(now) == MarketStatus.PRE


def test_dst_post_market():
    """July (EDT/DST) at 07:00 JST Tuesday -> POST."""
    now = _jst(2026, 7, 7, 7, 0)  # Tuesday
    assert get_market_status(now) == MarketStatus.POST


def test_closed_on_saturday():
    """Saturday -> CLOSED regardless of time."""
    now = _jst(2026, 7, 11, 23, 0)  # Saturday
    assert get_market_status(now) == MarketStatus.CLOSED


# ── Year / month boundaries ──────────────────────────────────────────────────

def test_session_window_year_boundary():
    """session_window spanning year change."""
    start, end = session_window("2026-12-31")
    assert start == "2026-12-31T21:00:00+09:00"
    assert end == "2027-01-01T06:00:00+09:00"


def test_current_trade_date_year_boundary():
    """Dec 31 23:00 JST -> trade_date is Dec 31 (not Jan 1)."""
    now = _jst(2026, 12, 31, 23, 0)
    assert current_trade_date(now) == "2026-12-31"


# ── Missing MarketStatus coverage ───────────────────────────────────────────

def test_std_post_market():
    """January (EST/STD) at 07:00 JST Tuesday -> POST."""
    now = _jst(2026, 1, 6, 7, 0)  # Tuesday
    assert get_market_status(now) == MarketStatus.POST


def test_std_rth_start_boundary():
    """STD RTH boundary: Jan 5 23:29 -> PRE, 23:30 -> RTH."""
    assert get_market_status(_jst(2026, 1, 5, 23, 29)) == MarketStatus.PRE
    assert get_market_status(_jst(2026, 1, 5, 23, 30)) == MarketStatus.RTH


def test_dst_rth_start_boundary():
    """DST RTH boundary: Jul 8 22:29 -> PRE, 22:30 -> RTH."""
    assert get_market_status(_jst(2026, 7, 8, 22, 29)) == MarketStatus.PRE
    assert get_market_status(_jst(2026, 7, 8, 22, 30)) == MarketStatus.RTH


# ── DST transition day ───────────────────────────────────────────────────────

def test_dst_transition_day_march_2026():
    """DST start day (Mar 8, 2026) produces consistent status without crash."""
    # Just before DST (Mar 7 = STD), just after (Mar 8 = DST)
    # Both should return a valid MarketStatus without error
    before = get_market_status(_jst(2026, 3, 7, 23, 0))   # Saturday -> CLOSED
    on_day = get_market_status(_jst(2026, 3, 9, 23, 0))    # Monday, DST active
    assert before == MarketStatus.CLOSED
    assert on_day == MarketStatus.RTH


# ── is_us_equity_session_open boundary ──────────────────────────────────────

def test_session_open_saturday_morning_just_before_end():
    """Saturday 05:59 JST -> still part of Friday session."""
    now = _jst(2026, 7, 11, 5, 59)  # Saturday morning
    assert is_us_equity_session_open(now) is True


def test_session_closed_saturday_exact_end():
    """Saturday 06:00 JST -> session ended, returns False."""
    now = _jst(2026, 7, 11, 6, 0)  # Saturday morning
    assert is_us_equity_session_open(now) is False
