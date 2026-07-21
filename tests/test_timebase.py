"""util/timebase.py のテスト：trade_date、session_window、休日、市場状態。

playbook T1-T5 と境界・エッジケースをカバーする。
"""

from datetime import datetime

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

# ── ヘルパー ─────────────────────────────────────────────────────────────────


def _jst(year, month, day, hour, minute=0):
    """JST タイムゾーン付き datetime を作成する。"""
    return datetime(year, month, day, hour, minute, tzinfo=JST)


# ── current_trade_date ───────────────────────────────────────────────────────


def test_t1_evening_session_returns_today():
    """T1: 22:00 JST → trade_date はカレンダー当日。"""
    now = _jst(2026, 7, 8, 22, 0)
    assert current_trade_date(now) == "2026-07-08"


def test_t2_after_midnight_returns_yesterday():
    """T2: 01:30 JST → trade_date はカレンダー前日。"""
    now = _jst(2026, 7, 9, 1, 30)
    assert current_trade_date(now) == "2026-07-08"


def test_t3_outside_session_returns_none():
    """T3: 12:00 JST → trade_date は None。"""
    now = _jst(2026, 7, 9, 12, 0)
    assert current_trade_date(now) is None


def test_t7_boundary_before_session_start():
    """20:59 JST → trade_date は None（セッション開始直前）。"""
    now = _jst(2026, 7, 8, 20, 59)
    assert current_trade_date(now) is None


def test_t8_boundary_exact_session_start():
    """21:00 JST → trade_date は当日（開始時刻ぴったり）。"""
    now = _jst(2026, 7, 8, 21, 0)
    assert current_trade_date(now) == "2026-07-08"


def test_t9_boundary_just_before_session_end():
    """05:59 JST → trade_date は前日（セッション終了直前）。"""
    now = _jst(2026, 7, 9, 5, 59)
    assert current_trade_date(now) == "2026-07-08"


def test_t10_boundary_exact_session_end():
    """06:00 JST → trade_date は None（終了時刻ぴったり）。"""
    now = _jst(2026, 7, 9, 6, 0)
    assert current_trade_date(now) is None


def test_midnight_returns_yesterday():
    """00:00 JST → trade_date は前日。"""
    now = _jst(2026, 7, 9, 0, 0)
    assert current_trade_date(now) == "2026-07-08"


def test_naive_datetime_treated_as_jst():
    """naive datetime は JST として扱われる。"""
    naive = datetime(2026, 7, 8, 22, 0)
    assert current_trade_date(naive) == "2026-07-08"


# ── session_window ───────────────────────────────────────────────────────────


def test_t4_session_window_boundaries():
    """T4: session_window('2026-07-08') → 正しい start/end。"""
    start, end = session_window("2026-07-08")
    assert start == "2026-07-08T21:00:00+09:00"
    assert end == "2026-07-09T06:00:00+09:00"


def test_session_window_month_boundary():
    """session_window が月をまたぐ場合。"""
    start, end = session_window("2026-07-31")
    assert start == "2026-07-31T21:00:00+09:00"
    assert end == "2026-08-01T06:00:00+09:00"


# ── 休日 ─────────────────────────────────────────────────────────────────────


def test_t5_holiday_detected():
    """T5: 2026-07-03（独立記念日の振替休日）は休日。"""
    assert is_holiday("2026-07-03") is True


def test_t11_non_holiday():
    """休日でない日は False を返す。"""
    assert is_holiday("2026-07-08") is False


def test_t15_load_holidays_returns_dict():
    """load_holidays は既知のエントリを含む dict を返す。"""
    holidays = load_holidays()
    assert isinstance(holidays, dict)
    assert "2026-07-03" in holidays
    assert "2026-12-25" in holidays  # クリスマス
    assert len(holidays) > 0


def test_is_holiday_with_explicit_dict():
    """is_holiday は明示的な holidays dict も受け入れる。"""
    custom = {"2026-07-04": "Test Holiday"}
    assert is_holiday("2026-07-04", holidays=custom) is True
    assert is_holiday("2026-07-05", holidays=custom) is False


# ── now_jst ──────────────────────────────────────────────────────────────────


def test_t6_now_jst_timezone():
    """now_jst は JST タイムゾーン付き datetime を返す。"""
    now = now_jst()
    assert now.tzinfo == JST


# ── is_us_equity_session_open ────────────────────────────────────────────────


def test_t12_weekend_session_closed():
    """土曜日 22:00 JST → セッションはオープンしない。"""
    now = _jst(2026, 7, 11, 22, 0)  # 土曜夕方
    assert is_us_equity_session_open(now) is False


def test_saturday_morning_belongs_to_friday_session():
    """土曜日 01:00 JST → trade_date は金曜 → セッションはオープン。"""
    # 2026-07-10 は金曜；そのセッションは 2026-07-11 06:00 JST（土曜朝）まで継続
    now = _jst(2026, 7, 11, 1, 0)  # 土曜朝
    assert is_us_equity_session_open(now) is True


def test_sunday_session_closed():
    """日曜日はいつでもセッションはオープンしない。"""
    now = _jst(2026, 7, 12, 22, 0)  # 日曜夕方
    assert is_us_equity_session_open(now) is False


def test_t13_holiday_session_closed():
    """休日 22:00 JST → セッションはオープンしない。"""
    # 2026-07-03 は独立記念日の振替休日；セッションは 2026-07-02 21:00
    # クリスマス：2026-12-25 は休日、セッション日は 2026-12-24
    now = _jst(2026, 12, 24, 22, 0)  # 木曜夕方、trade_date=2026-12-24? いや…
    # 実際 2026-12-24 22:00 → trade_date=2026-12-24 で、これは休日ではない。
    # 2026-12-25 が休日。当てるには：2026-12-25 01:00 → trade_date=2026-12-24。うーん。
    # 2026-01-01（元日）を使う。trade_date=2026-01-01 は 2026-01-01 22:00 または 2025-12-31 01:00
    # 休日データは 2026 のみ。trade_date=2026-01-01 のケース：2026-01-01 22:00 JST
    now = _jst(2026, 1, 1, 22, 0)  # 木曜夕方、trade_date=2026-01-01（元日）
    assert is_us_equity_session_open(now) is False


def test_t14_weekday_non_holiday_session_open():
    """平日かつ休日でない日の 22:00 JST → セッションはオープン。"""
    # 2026-07-08 は水曜で休日ではない
    now = _jst(2026, 7, 8, 22, 0)
    assert is_us_equity_session_open(now) is True


def test_session_closed_outside_hours():
    """平日かつ休日でない日の 12:00 JST → セッションはオープンしない（時間外）。"""
    now = _jst(2026, 7, 8, 12, 0)
    assert is_us_equity_session_open(now) is False


# ── get_market_status ────────────────────────────────────────────────────────


def test_t16_dst_rth():
    """7 月（EDT/DST）の平日 23:00 JST → RTH。"""
    # 2026-07-08 は水曜
    now = _jst(2026, 7, 8, 23, 0)
    assert get_market_status(now) == MarketStatus.RTH


def test_t17_std_rth():
    """1 月（EST/STD）の平日 00:00 JST → RTH（深夜セッション部分）。"""
    # 2026-01-06 は火曜（月曜セッションの翌日）
    now = _jst(2026, 1, 6, 0, 0)
    assert get_market_status(now) == MarketStatus.RTH


def test_t18_closed_at_noon():
    """平日 12:00 JST → CLOSED。"""
    now = _jst(2026, 7, 8, 12, 0)
    assert get_market_status(now) == MarketStatus.CLOSED


def test_dst_pre_market():
    """7 月（EDT/DST）の平日 18:00 JST → PRE。"""
    now = _jst(2026, 7, 8, 18, 0)
    assert get_market_status(now) == MarketStatus.PRE


def test_std_pre_market():
    """1 月（EST/STD）の平日 19:00 JST → PRE。"""
    now = _jst(2026, 1, 5, 19, 0)  # 月曜
    assert get_market_status(now) == MarketStatus.PRE


def test_dst_post_market():
    """7 月（EDT/DST）の火曜 07:00 JST → POST。"""
    now = _jst(2026, 7, 7, 7, 0)  # 火曜
    assert get_market_status(now) == MarketStatus.POST


def test_closed_on_saturday():
    """土曜日 → 時間に関わらず CLOSED。"""
    now = _jst(2026, 7, 11, 23, 0)  # 土曜
    assert get_market_status(now) == MarketStatus.CLOSED


# ── 年 / 月の境界 ────────────────────────────────────────────────────────────


def test_session_window_year_boundary():
    """session_window が年をまたぐ場合。"""
    start, end = session_window("2026-12-31")
    assert start == "2026-12-31T21:00:00+09:00"
    assert end == "2027-01-01T06:00:00+09:00"


def test_current_trade_date_year_boundary():
    """12 月 31 日 23:00 JST → trade_date は 12 月 31 日（1 月 1 日ではない）。"""
    now = _jst(2026, 12, 31, 23, 0)
    assert current_trade_date(now) == "2026-12-31"


# ── 未カバーの MarketStatus ─────────────────────────────────────────────────


def test_std_post_market():
    """1 月（EST/STD）の火曜 07:00 JST → POST。"""
    now = _jst(2026, 1, 6, 7, 0)  # 火曜
    assert get_market_status(now) == MarketStatus.POST


def test_std_rth_start_boundary():
    """STD RTH 境界：1 月 5 日 23:29 → PRE、23:30 → RTH。"""
    assert get_market_status(_jst(2026, 1, 5, 23, 29)) == MarketStatus.PRE
    assert get_market_status(_jst(2026, 1, 5, 23, 30)) == MarketStatus.RTH


def test_dst_rth_start_boundary():
    """DST RTH 境界：7 月 8 日 22:29 → PRE、22:30 → RTH。"""
    assert get_market_status(_jst(2026, 7, 8, 22, 29)) == MarketStatus.PRE
    assert get_market_status(_jst(2026, 7, 8, 22, 30)) == MarketStatus.RTH


# ── DST 切り替え日 ───────────────────────────────────────────────────────────


def test_dst_transition_day_march_2026():
    """DST 開始日（2026-03-08）でも一貫した状態を返し、クラッシュしない。"""
    # DST 直前（3/7 = STD）、直後（3/9 = DST）
    # どちらも有効な MarketStatus をエラーなく返す
    before = get_market_status(_jst(2026, 3, 7, 23, 0))  # 土曜 → CLOSED
    on_day = get_market_status(_jst(2026, 3, 9, 23, 0))  # 月曜、DST 有効
    assert before == MarketStatus.CLOSED
    assert on_day == MarketStatus.RTH


# ── is_us_equity_session_open の境界 ────────────────────────────────────────


def test_session_open_saturday_morning_just_before_end():
    """土曜日 05:59 JST → まだ金曜セッションの一部。"""
    now = _jst(2026, 7, 11, 5, 59)  # 土曜朝
    assert is_us_equity_session_open(now) is True


def test_session_closed_saturday_exact_end():
    """土曜日 06:00 JST → セッション終了、False を返す。"""
    now = _jst(2026, 7, 11, 6, 0)  # 土曜朝
    assert is_us_equity_session_open(now) is False
