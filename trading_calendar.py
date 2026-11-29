"""US holidays for COMEX gold (CME Globex), from the holiday rules (no download, nothing to keep updated).

  closed: no trading for that trade date at all, so no NY call that day, no overnight/Asia call the evening
          before, and no Sunday gap call if it is the Monday.  New Year's Day, Good Friday, Christmas Day.
  short:  the exchange trades but stops early (US holidays and the days around Thanksgiving and Christmas).
          Calls are still made, labelled as a short session; grading flags them as thin.

Checked against ~2 years of hourly GC prices (research/calendar_check.py, 2026-11-29): all 5 'closed' days in
the data had no bars; every 'short' day had fewer bars or stopped by mid-afternoon, except two holiday Mondays
where Yahoo has no bars at all (a data gap). Not modelled: exact early-close times, and the occasional early
close before Independence Day (e.g. Thu 2025-07-03); grading's thin-session check catches those.
"""
from __future__ import annotations

import datetime as dt
from functools import lru_cache


def easter(y: int) -> dt.date:
    """Gregorian Easter Sunday (anonymous algorithm)."""
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    return dt.date(y, month, day)


def nth_weekday(y: int, month: int, weekday: int, n: int) -> dt.date:
    """n-th given weekday of the month (n = -1 for the last)."""
    if n > 0:
        d = dt.date(y, month, 1)
        d += dt.timedelta(days=(weekday - d.weekday()) % 7)
        return d + dt.timedelta(weeks=n - 1)
    d = dt.date(y + (month == 12), month % 12 + 1, 1) - dt.timedelta(days=1)
    return d - dt.timedelta(days=(d.weekday() - weekday) % 7)


def observed(d: dt.date) -> dt.date:
    """Saturday holidays are observed on Friday, Sunday holidays on Monday."""
    return d - dt.timedelta(days=1) if d.weekday() == 5 else d + dt.timedelta(days=1) if d.weekday() == 6 else d


@lru_cache(maxsize=None)
def special_days(year: int) -> dict:
    out: dict[dt.date, tuple[str, str]] = {}
    ny = dt.date(year, 1, 1)
    if ny.weekday() != 5:                       # a Saturday New Year's Day isn't moved to the old year
        out[observed(ny)] = ("closed", "New Year's Day")
    out[easter(year) - dt.timedelta(days=2)] = ("closed", "Good Friday")
    xmas = observed(dt.date(year, 12, 25))
    out[xmas] = ("closed", "Christmas")
    shorts = {
        nth_weekday(year, 1, 0, 3): "Martin Luther King Jr. Day",
        nth_weekday(year, 2, 0, 3): "Presidents' Day",
        nth_weekday(year, 5, 0, -1): "Memorial Day",
        observed(dt.date(year, 7, 4)): "Independence Day",
        nth_weekday(year, 9, 0, 1): "Labor Day",
    }
    if year >= 2022:
        shorts[observed(dt.date(year, 6, 19))] = "Juneteenth"
    thanks = nth_weekday(year, 11, 3, 4)
    shorts[thanks] = "Thanksgiving"
    shorts[thanks + dt.timedelta(days=1)] = "day after Thanksgiving"
    eve = xmas - dt.timedelta(days=1)
    if eve.weekday() < 5:
        shorts[eve] = "Christmas Eve"
    for d, name in shorts.items():
        out.setdefault(d, ("short", name))
    return out


def status(day: dt.date) -> tuple[str, str | None]:
    """('closed' | 'short' | 'open', holiday name)."""
    s = special_days(day.year).get(day)
    return s if s else ("open", None)


def is_closed(day: dt.date) -> bool:
    return status(day)[0] == "closed"


def next_weekday(day: dt.date) -> dt.date:
    d = day + dt.timedelta(days=1)
    while d.weekday() >= 5:
        d += dt.timedelta(days=1)
    return d


def trade_date(kind: str, day: dt.date) -> dt.date:
    """The exchange trade date a session belongs to: NY is its own day; an evening session (overnight, Asia)
    and the Sunday reopen belong to the next weekday."""
    return day if kind == "ny" else next_weekday(day)


def upcoming(start: dt.date, days: int = 30) -> list[dict]:
    """Closed and short days in the next `days` days, for the app."""
    out = []
    for i in range(days):
        d = start + dt.timedelta(days=i)
        st, name = status(d)
        if st != "open" and d.weekday() < 5:
            out.append({"date": d.isoformat(), "status": st, "name": name})
    return out
