"""Timebase: trade_date、セッションウインドウ、市場時間の信頼できる唯一の情報源。

RM-01 (EXTRACT) として、レガシー ``state_io.py`` から ``session_window``、JST、``now_jst`` を、
``trading_utils.py`` から ``MarketStatus``、``get_market_status``、``_is_us_dst`` を抽出した。

重要な追加要素（レガシーにはない）: ``current_trade_date``。
これは JST 時刻を米国取引セッションの論理日付にマッピングし、
カレンダー日のみのセッション照合によるバグを防ぐ。

RM-01 に従いレガシーから廃止したもの:
    - load_state / save_state_atomic / decisions JSONL
    - get_jst_date（誤解を招く名前のため current_trade_date に置き換え）
    - .state/YYYY-MM-DD.json 状態ファイル操作のすべて
"""

from __future__ import annotations

from datetime import datetime, timedelta
from enum import Enum
from functools import lru_cache
from typing import NamedTuple
from zoneinfo import ZoneInfo

from trade_core.config import load_holidays

JST = ZoneInfo("Asia/Tokyo")

SESSION_START_HOUR = 21  # JST - コアセッション監視の開始時刻
SESSION_END_HOUR = 6  # JST - コアセッション監視の終了時刻

_NY_TZ = ZoneInfo("America/New_York")


class MarketStatus(str, Enum):
    """JST 基準・DST 対応の米国市場セッション状態。"""

    CLOSED = "CLOSED"
    PRE = "PRE"  # 夏時間（DST）: 17:00-22:29 JST / 標準時（STD）: 18:00-23:29 JST
    RTH = "RTH"  # 夏時間（DST）: 22:30-04:59 JST / 標準時（STD）: 23:30-05:59 JST
    POST = "POST"  # 夏時間（DST）: 05:00-08:59 JST / 標準時（STD）: 06:00-09:59 JST


class _MarketHours(NamedTuple):
    """JST の 1 日経過分数（minutes-of-day）による市場セッション境界。"""

    pre_start: int
    rth_start: int
    rth_end: int
    post_end: int


# ローカル NY 時刻から導出:
#   PRE 04:00-09:29, RTH 09:30-15:59, POST 16:00-19:59 （NY ローカル）
#   EDT (UTC-4): PRE 17:00, RTH 22:30-04:59, POST 05:00-08:59 JST
_DST = _MarketHours(
    pre_start=17 * 60, rth_start=22 * 60 + 30, rth_end=5 * 60, post_end=9 * 60
)
# EST (UTC-5) は EDT より 1 時間遅いため、JST の境界はすべて +60 分ずれる。
_STD = _MarketHours(*(v + 60 for v in _DST))


def now_jst() -> datetime:
    """JST での現在日時を返す。"""
    return datetime.now(JST)


def _resolve_jst(now: datetime | None = None) -> datetime:
    """*now* を JST タイムゾーン付きの datetime にする（デフォルトは現在時刻）。"""
    if now is None:
        return now_jst()
    if now.tzinfo is None:
        return now.replace(tzinfo=JST)
    return now


def current_trade_date(now: datetime | None = None) -> str | None:
    """JST タイムスタンプを米国取引セッションの論理日付にマッピングする。

    コアセッション時間内なら ``YYYY-MM-DD`` 文字列を、それ以外なら ``None`` を返す。

    ルール（重要なバグ防止）:
        21:00 <= t < 24:00  -> カレンダー当日
        00:00 <= t < 06:00  -> カレンダー前日
        それ以外             -> None（コアセッション外）

    日次の照会は ``datetime.now().date()`` を直接使うのではなく、
    この関数を呼び出さなければならない。
    """
    now = _resolve_jst(now)
    h = now.hour

    if h >= SESSION_START_HOUR:
        return now.strftime("%Y-%m-%d")
    if h < SESSION_END_HOUR:
        return (now - timedelta(days=1)).strftime("%Y-%m-%d")
    return None


def session_window(trade_date: str) -> tuple[str, str]:
    """米国取引セッションの ISO8601 境界 (start_ts, end_ts) を返す。

    *trade_date* に対して:
        start = '{trade_date}T21:00:00+09:00'
        end   = '{trade_date+1}T06:00:00+09:00'

    このウインドウ内に記録されたスナップショット、判定、アラートは
    *trade_date* のセッションに属する。
    """
    d = datetime.strptime(trade_date, "%Y-%m-%d").date()
    next_day = d + timedelta(days=1)
    return (
        f"{trade_date}T{SESSION_START_HOUR:02d}:00:00+09:00",
        f"{next_day.isoformat()}T{SESSION_END_HOUR:02d}:00:00+09:00",
    )


def is_holiday(date_str: str, holidays: dict[str, str] | None = None) -> bool:
    """*date_str* (YYYY-MM-DD) が米国市場の休日なら True を返す。"""
    if holidays is None:
        holidays = load_holidays()
    return date_str in holidays


@lru_cache(maxsize=400)
def _is_ny_dst(ny_date_str: str) -> bool:
    """指定された NY カレンダー日に米国夏時間（EDT）が適用されていれば True を返す。"""
    d = datetime.strptime(ny_date_str, "%Y-%m-%d")
    noon = datetime(d.year, d.month, d.day, 12, 0, tzinfo=_NY_TZ)
    return bool(noon.dst())


def _is_us_dst(jst_dt: datetime) -> bool:
    """*jst_dt* の NY 日付において米国夏時間（EDT）が適用されていれば True を返す。"""
    ny = jst_dt.astimezone(_NY_TZ)
    return _is_ny_dst(f"{ny.year:04d}-{ny.month:02d}-{ny.day:02d}")


def get_market_status(now: datetime | None = None) -> MarketStatus:
    """JST 時刻に基づいて現在の米国市場セッションを返す。

    DST は ``zoneinfo`` (America/New_York) によって自動検出される:
      * 夏時間（EDT）: RTH 22:30-05:00 JST
      * 標準時（EST）: RTH 23:30-06:00 JST
    """
    now = _resolve_jst(now)
    wd = now.weekday()  # 0=月 ... 6=日
    h = _DST if _is_us_dst(now) else _STD
    m = now.hour * 60 + now.minute

    # RTH は常に深夜をまたぐ: 深夜前（月-金）+ 深夜後（火-土）
    if (wd <= 4 and m >= h.rth_start) or (1 <= wd <= 5 and m < h.rth_end):
        return MarketStatus.RTH
    if wd <= 4 and h.pre_start <= m < h.rth_start:
        return MarketStatus.PRE
    if 1 <= wd <= 5 and h.rth_end <= m < h.post_end:
        return MarketStatus.POST
    return MarketStatus.CLOSED


def is_us_equity_session_open(now: datetime | None = None) -> bool:
    """米国株式のコアセッションが稼働中なら True を返す。

    3 つの条件を確認する:
        1. 現在時刻がコアセッション時間内（21:00-06:00 JST）である
        2. 導出された trade_date が平日（月-金）である
        3. 米国市場の休日でない

    ブローカー接続やゲートウェイの状態は確認しない。
    それは Runtime の責任範囲である。
    """
    now = _resolve_jst(now)
    td = current_trade_date(now)
    if td is None:
        return False
    # 生の JST 日付ではなく、TRADE DATE の曜日を確認する。
    # 土曜朝（00:00-06:00 JST）は金曜の trade_date にマップされるため、
    # セッションはまだ開いている。
    td_weekday = datetime.strptime(td, "%Y-%m-%d").weekday()
    if td_weekday >= 5:
        return False
    return not is_holiday(td)
