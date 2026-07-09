"""Timebase: single source of truth for trade_date, session windows, and market hours.

RM-01 (EXTRACT) from legacy ``state_io.py`` (session_window, JST, now_jst) and
``trading_utils.py`` (MarketStatus, get_market_status, _is_us_dst).

Critical addition (not in legacy): ``current_trade_date`` which maps JST time
to the US trading session's logical date, preventing the calendar-day-only
session query bug.

Discarded from legacy (per RM-01):
    - load_state / save_state_atomic / decisions JSONL
    - get_jst_date (misleading name, replaced by current_trade_date)
    - all .state/YYYY-MM-DD.json state file operations
"""

from __future__ import annotations

from datetime import datetime, timedelta
from enum import Enum
from functools import lru_cache
from typing import NamedTuple
from zoneinfo import ZoneInfo

from trade_core.config import load_holidays

JST = ZoneInfo("Asia/Tokyo")

SESSION_START_HOUR = 21   # JST - core session monitoring starts
SESSION_END_HOUR = 6      # JST - core session monitoring ends

_NY_TZ = ZoneInfo("America/New_York")


class MarketStatus(str, Enum):
    """US market session status (JST-based, DST-aware)."""

    CLOSED = "CLOSED"
    PRE = "PRE"       # DST: 17:00-22:29 JST / STD: 18:00-23:29 JST
    RTH = "RTH"       # DST: 22:30-04:59 JST / STD: 23:30-05:59 JST
    POST = "POST"     # DST: 05:00-08:59 JST / STD: 06:00-09:59 JST


class _MarketHours(NamedTuple):
    """Market session boundaries in minutes-of-day (JST)."""
    pre_start: int
    rth_start: int
    rth_end: int
    post_end: int


# Derived from NY local times:
#   PRE 04:00-09:29, RTH 09:30-15:59, POST 16:00-19:59 (NY local)
#   EDT (UTC-4): PRE 17:00, RTH 22:30-04:59, POST 05:00-08:59 JST
_DST = _MarketHours(pre_start=17 * 60, rth_start=22 * 60 + 30,
                     rth_end=5 * 60, post_end=9 * 60)
# EST (UTC-5) is 1h behind EDT, so all JST boundaries shift +60 min.
_STD = _MarketHours(*(v + 60 for v in _DST))


def now_jst() -> datetime:
    """Return current datetime in JST."""
    return datetime.now(JST)


def _resolve_jst(now: datetime | None = None) -> datetime:
    """Ensure *now* is a JST-aware datetime (defaults to current time)."""
    if now is None:
        return now_jst()
    if now.tzinfo is None:
        return now.replace(tzinfo=JST)
    return now


def current_trade_date(now: datetime | None = None) -> str | None:
    """Map a JST timestamp to the US trading session's logical date.

    Returns ``YYYY-MM-DD`` string or ``None`` if outside core session hours.

    Rules (critical bug-prevention):
        21:00 <= t < 24:00  -> calendar_today
        00:00 <= t < 06:00  -> calendar_yesterday
        else                -> None (outside core session)

    All daily queries must call this function instead of using
    ``datetime.now().date()`` directly.
    """
    now = _resolve_jst(now)
    h = now.hour

    if h >= SESSION_START_HOUR:
        return now.strftime("%Y-%m-%d")
    if h < SESSION_END_HOUR:
        return (now - timedelta(days=1)).strftime("%Y-%m-%d")
    return None


def session_window(trade_date: str) -> tuple[str, str]:
    """Return (start_ts, end_ts) ISO8601 boundaries for a US trading session.

    For trade_date *trade_date*, returns:
        start = '{trade_date}T21:00:00+09:00'
        end   = '{trade_date+1}T06:00:00+09:00'

    Snapshots, decisions, and alerts recorded during this window belong
    to *trade_date*'s session.
    """
    d = datetime.strptime(trade_date, "%Y-%m-%d").date()
    next_day = d + timedelta(days=1)
    return (
        f"{trade_date}T{SESSION_START_HOUR:02d}:00:00+09:00",
        f"{next_day.isoformat()}T{SESSION_END_HOUR:02d}:00:00+09:00",
    )


def is_holiday(date_str: str, holidays: dict[str, str] | None = None) -> bool:
    """Return True if *date_str* (YYYY-MM-DD) is a US market holiday."""
    if holidays is None:
        holidays = load_holidays()
    return date_str in holidays


@lru_cache(maxsize=400)
def _is_ny_dst(ny_date_str: str) -> bool:
    """Return True if US DST (EDT) is active on the given NY calendar date."""
    d = datetime.strptime(ny_date_str, "%Y-%m-%d")
    noon = datetime(d.year, d.month, d.day, 12, 0, tzinfo=_NY_TZ)
    return bool(noon.dst())


def _is_us_dst(jst_dt: datetime) -> bool:
    """Return True if US DST (EDT) is active on the NY date of *jst_dt*."""
    ny = jst_dt.astimezone(_NY_TZ)
    return _is_ny_dst(f"{ny.year:04d}-{ny.month:02d}-{ny.day:02d}")


def get_market_status(now: datetime | None = None) -> MarketStatus:
    """Return current US market session based on JST time.

    DST is detected automatically via ``zoneinfo`` (America/New_York):
      * Summer (EDT): RTH 22:30-05:00 JST
      * Winter (EST): RTH 23:30-06:00 JST
    """
    now = _resolve_jst(now)
    wd = now.weekday()  # 0=Mon ... 6=Sun
    h = _DST if _is_us_dst(now) else _STD
    m = now.hour * 60 + now.minute

    # RTH always spans midnight: pre-midnight (Mon-Fri) + post-midnight (Tue-Sat)
    if (wd <= 4 and m >= h.rth_start) or (1 <= wd <= 5 and m < h.rth_end):
        return MarketStatus.RTH
    if wd <= 4 and h.pre_start <= m < h.rth_start:
        return MarketStatus.PRE
    if 1 <= wd <= 5 and h.rth_end <= m < h.post_end:
        return MarketStatus.POST
    return MarketStatus.CLOSED


def is_us_equity_session_open(now: datetime | None = None) -> bool:
    """Return True when the US equity core session is active.

    Checks three conditions:
        1. Current time falls within core session hours (21:00-06:00 JST)
        2. The resulting trade_date is a weekday (Mon-Fri)
        3. It is not a US market holiday

    Does NOT check broker connectivity or gateway health. That is
    the Runtime's responsibility.
    """
    now = _resolve_jst(now)
    td = current_trade_date(now)
    if td is None:
        return False
    # Check weekday on the TRADE DATE, not the raw JST date.
    # Saturday morning (00:00-06:00 JST) maps to Friday's trade_date,
    # so the session is still open.
    td_weekday = datetime.strptime(td, "%Y-%m-%d").weekday()
    if td_weekday >= 5:
        return False
    return not is_holiday(td)
