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

import json
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from zoneinfo import ZoneInfo

from trade_core.config import HOLIDAYS_PATH

JST = timezone(timedelta(hours=9))

SESSION_START_HOUR = 21   # JST - core session monitoring starts
SESSION_END_HOUR = 6      # JST - core session monitoring ends

_NY_TZ = ZoneInfo("America/New_York")


class MarketStatus(str, Enum):
    """US market session status (JST-based, DST-aware)."""

    CLOSED = "CLOSED"
    PRE = "PRE"       # DST: 17:00-22:29 JST / STD: 18:00-23:29 JST
    RTH = "RTH"       # DST: 22:30-04:59 JST / STD: 23:30-05:59 JST
    POST = "POST"     # DST: 05:00-08:59 JST / STD: 06:00-09:59 JST


# Market-hours boundary sets in minutes-of-day (JST).
# Derived from NY local times:
#   PRE 04:00-09:29, RTH 09:30-15:59, POST 16:00-19:59 (NY local)
#   EDT (UTC-4): PRE 17:00, RTH 22:30-04:59, POST 05:00-08:59 JST
#   EST (UTC-5): PRE 18:00, RTH 23:30-05:59, POST 06:00-09:59 JST
_DST_HOURS = {
    "pre_start": 17 * 60,          # 17:00
    "rth_start": 22 * 60 + 30,     # 22:30
    "rth_end": 5 * 60,             # 05:00
    "post_end": 9 * 60,            # 09:00
}
_STD_HOURS = {
    "pre_start": 18 * 60,          # 18:00
    "rth_start": 23 * 60 + 30,     # 23:30
    "rth_end": 6 * 60,             # 06:00
    "post_end": 10 * 60,           # 10:00
}


def now_jst() -> datetime:
    """Return current datetime in JST."""
    return datetime.now(JST)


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
    if now is None:
        now = now_jst()
    elif now.tzinfo is None:
        now = now.replace(tzinfo=JST)

    hour = now.hour

    if SESSION_START_HOUR <= hour < 24:
        return now.strftime("%Y-%m-%d")
    elif 0 <= hour < SESSION_END_HOUR:
        yesterday = now - timedelta(days=1)
        return yesterday.strftime("%Y-%m-%d")
    else:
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


def load_holidays(path: Path | str | None = None) -> dict[str, str]:
    """Load US market holidays from JSON file.

    Returns a dict mapping ``"YYYY-MM-DD"`` to holiday name string.
    """
    holidays_path = Path(path) if path else HOLIDAYS_PATH
    with open(holidays_path) as f:
        data = json.load(f)
    return data["holidays"]


def is_holiday(date_str: str, holidays: dict[str, str] | None = None) -> bool:
    """Return True if *date_str* (YYYY-MM-DD) is a US market holiday."""
    if holidays is None:
        holidays = load_holidays()
    return date_str in holidays


def _is_us_dst(jst_dt: datetime) -> bool:
    """Return True if US DST (EDT) is active on the calendar date of *jst_dt*.

    Uses ``zoneinfo`` to inspect the UTC offset of the local NY date
    corresponding to the given JST instant. Local noon avoids the 02:00
    DST transition ambiguity.
    """
    ny_aware = jst_dt.astimezone(_NY_TZ)
    ny_noon = datetime(
        ny_aware.year, ny_aware.month, ny_aware.day, 12, 0,
        tzinfo=_NY_TZ,
    )
    return ny_noon.dst() is not None and ny_noon.dst().total_seconds() != 0


def get_market_status(now: datetime | None = None) -> MarketStatus:
    """Return current US market session based on JST time.

    DST is detected automatically via ``zoneinfo`` (America/New_York):
      * Summer (EDT): RTH 22:30-05:00 JST
      * Winter (EST): RTH 23:30-06:00 JST
    """
    if now is None:
        now = now_jst()
    elif now.tzinfo is None:
        now = now.replace(tzinfo=JST)

    wd = now.weekday()  # 0=Mon ... 6=Sun
    hours = _DST_HOURS if _is_us_dst(now) else _STD_HOURS
    now_min = now.hour * 60 + now.minute

    pre_start = hours["pre_start"]
    rth_start = hours["rth_start"]
    rth_end = hours["rth_end"]
    post_end = hours["post_end"]

    is_session_day = wd <= 4              # Mon-Fri
    is_day_after_session = 1 <= wd <= 5   # Tue-Sat

    # RTH spans midnight (e.g. 22:30 -> 05:00), so split into two ranges.
    if rth_start > rth_end:
        if is_session_day and now_min >= rth_start:
            return MarketStatus.RTH
        if is_day_after_session and now_min < rth_end:
            return MarketStatus.RTH
    else:
        if is_session_day and rth_start <= now_min < rth_end:
            return MarketStatus.RTH

    if is_session_day and pre_start <= now_min < rth_start:
        return MarketStatus.PRE

    if is_day_after_session and rth_end <= now_min < post_end:
        return MarketStatus.POST

    return MarketStatus.CLOSED


def is_us_equity_session_open(now: datetime | None = None) -> bool:
    """Return True when the US equity core session is active.

    Checks three conditions:
        1. Current time falls within core session hours (21:00-06:00 JST)
        2. It is a weekday (Mon-Fri)
        3. It is not a US market holiday

    Does NOT check broker connectivity or gateway health. That is
    the Runtime's responsibility.
    """
    if now is None:
        now = now_jst()
    elif now.tzinfo is None:
        now = now.replace(tzinfo=JST)

    if now.weekday() >= 5:
        return False

    trade_date = current_trade_date(now)
    if trade_date is None:
        return False

    if is_holiday(trade_date):
        return False

    return True
