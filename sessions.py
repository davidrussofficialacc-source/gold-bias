"""The one definition of each call's session, used by the live app (engine, store grading), the backtest and
the expected-range model. Before 2026-11-29 these lived in three places and drifted apart (AUDIT_REPORT S1, S3).

All times are US Eastern (zoneinfo America/New_York), so daylight-saving changes keep the same clock times.
Sessions never span the 02:00 DST switch (it falls on a Sunday morning, when gold is closed), except the
Sunday-gap window, whose length in UTC is therefore 49, 50 or 51 hours.

Reference and end prices (grading rule v1, store.grade_pending; the backtest uses the hourly equivalent):
  ny / overnight / asia: open of the first bar at/after max(session start, call time) -> close of the last
                         bar before the session end
  sunday:                last price before Friday 17:00 -> last price before Sunday 19:00
Exchange holidays (trading_calendar.py): no session on a closed trade date; short sessions are labelled.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from zoneinfo import ZoneInfo

import trading_calendar

ET = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class Spec:
    kind: str
    start: dt.time              # clock time the session opens (ET)
    end: dt.time                # clock time it closes (ET)
    end_day: int                # days after the start day that it closes
    due: dt.time                # when the official call is made (ET), on the call's day
    start_days: tuple           # weekdays (Mon=0 .. Sun=6) a session starts on
    min_bars: int               # hourly bars a historical session needs to be used in the backtest
    label: str


SPECS = {
    "ny": Spec("ny", dt.time(8), dt.time(17), 0, dt.time(7, 35), (0, 1, 2, 3, 4), 6, "New York"),
    "overnight": Spec("overnight", dt.time(18), dt.time(8), 1, dt.time(17, 30), (6, 0, 1, 2, 3), 8, "Overnight"),
    "asia": Spec("asia", dt.time(18), dt.time(2), 1, dt.time(17, 30), (6, 0, 1, 2, 3), 5, "Asia"),
    # Sunday gap: the call's day is the Sunday; the window starts at Friday's 17:00 close.
    "sunday": Spec("sunday", dt.time(17), dt.time(19), 2, dt.time(17, 15), (6,), 0, "Sunday gap"),
}


def has_session(kind: str, day: dt.date) -> bool:
    """Is there a session (and so a call) of this kind for `day`? Weekday rules plus exchange holidays:
    no session whose trade date the exchange is closed (trading_calendar)."""
    if day.weekday() not in SPECS[kind].start_days:
        return False
    return not trading_calendar.is_closed(trading_calendar.trade_date(kind, day))


def holiday_note(kind: str, day: dt.date) -> str | None:
    """'Short session: Christmas Eve ...' when the session's trade date closes early."""
    st, name = trading_calendar.status(trading_calendar.trade_date(kind, day))
    if st == "short":
        return f"Short session ({name}): the exchange stops trading early, so trading is thin."
    return None


def window(kind: str, day: dt.date) -> tuple[dt.datetime, dt.datetime]:
    """(start, end) of the session for the call made on `day`."""
    s = SPECS[kind]
    if kind == "sunday":
        friday = day - dt.timedelta(days=2)
        return dt.datetime.combine(friday, s.start, ET), dt.datetime.combine(day, s.end, ET)
    return (dt.datetime.combine(day, s.start, ET),
            dt.datetime.combine(day + dt.timedelta(days=s.end_day), s.end, ET))


def hours(kind: str) -> float:
    """Nominal length in clock hours (what the range model scales volatility by)."""
    s = SPECS[kind]
    a = dt.datetime.combine(dt.date(2001, 1, 1), s.start)
    b = dt.datetime.combine(dt.date(2001, 1, 1) + dt.timedelta(days=s.end_day), s.end)
    return (b - a).total_seconds() / 3600


def due_time(kind: str, day: dt.date) -> dt.datetime:
    return dt.datetime.combine(day, SPECS[kind].due, ET)


def deadline(kind: str, day: dt.date) -> dt.datetime:
    """After this a call can't be graded from its intended start, so it counts as delayed. Sunday is graded
    from Friday's close, so its deadline is the Sunday 18:00 reopen."""
    if kind == "sunday":
        return dt.datetime.combine(day, dt.time(18), ET)
    return window(kind, day)[0]


DAILY_CLOSE = dt.time(16, 15)      # latest US daily close used (GVZ, VIX); everything else closes earlier


def last_close_day(kind: str, day: dt.date) -> dt.date:
    """The latest calendar day whose daily closes are known when the call is due: the same day for the
    17:30 calls, the day before for the 07:35 NY call. (Weekends are handled by .asof on the daily data.)"""
    return day if SPECS[kind].due >= DAILY_CLOSE else day - dt.timedelta(days=1)


def hourly_slice(hourly, kind: str, day: dt.date):
    """The hourly bars of one historical session, or None if it isn't complete enough to use.
    Requires the first bar to be at the session start and at least min_bars bars."""
    if kind == "sunday" or not has_session(kind, day):
        return None
    s, e = window(kind, day)
    seg = hourly[(hourly.index >= s) & (hourly.index < e)]
    if len(seg) < SPECS[kind].min_bars or seg.index[0] != s:
        return None
    return seg
