"""Backup gold price: the PAXG gold token (one token = one troy ounce of London gold), from public crypto-exchange
APIs. They are free, need no key and trade 24/7. Tried in turn: Coinbase, Kraken, Bitstamp.

It is a CROSS-CHECK only. Calls and grading stay on Yahoo's gold futures price (GC=F), so the frozen model v1 and
grading rule v1 are unchanged. PAXG tracks spot gold, which sits a fairly steady gap below futures, so the two are
compared by percent MOVES over the same window, never by price.

What it catches:
- Yahoo late: gold is trading, the token has fresh prices, but Yahoo's last bar is old.
- Yahoo wrong: over the same 2 hours, Yahoo and the token moved by clearly different amounts.
- Grading: each graded session also records the token's move, and flags a disagreement for a manual look.
"""
from __future__ import annotations

import datetime as dt

import pandas as pd
import requests

from data import ET, cached

UA = {"User-Agent": "gold-bias/1.0"}
AGREE = 0.003          # moves within 0.3 points of a percent agree (the token's premium wobbles a little)
LATE_MIN = 45          # Yahoo is "late" if its last 15-minute bar ended more than this long ago while gold trades


def _frame(rows) -> pd.DataFrame | None:
    """rows: (unix seconds, open, high, low, close) -> ET-indexed bars, oldest first."""
    if not rows:
        return None
    df = pd.DataFrame(rows, columns=["t", "Open", "High", "Low", "Close"]).astype(float)
    df.index = pd.to_datetime(df.pop("t"), unit="s", utc=True).dt.tz_convert(ET)
    return df.sort_index()


def _coinbase():
    r = requests.get("https://api.exchange.coinbase.com/products/PAXG-USD/candles",
                     params={"granularity": 900}, headers=UA, timeout=15)
    r.raise_for_status()
    return _frame([(x[0], x[3], x[2], x[1], x[4]) for x in r.json()])          # [time, low, high, open, close, vol]


def _kraken():
    r = requests.get("https://api.kraken.com/0/public/OHLC", params={"pair": "PAXGUSD", "interval": 15},
                     headers=UA, timeout=15)
    r.raise_for_status()
    j = r.json()
    if j.get("error"):
        raise RuntimeError("; ".join(j["error"]))
    rows = next(v for k, v in j["result"].items() if k != "last")
    return _frame([(x[0], x[1], x[2], x[3], x[4]) for x in rows])              # [time, o, h, l, c, vwap, vol, n]


def _bitstamp():
    r = requests.get("https://www.bitstamp.net/api/v2/ohlc/paxgusd/", params={"step": 900, "limit": 300},
                     headers=UA, timeout=15)
    r.raise_for_status()
    return _frame([(x["timestamp"], x["open"], x["high"], x["low"], x["close"]) for x in r.json()["data"]["ohlc"]])


SOURCES = (("Coinbase", _coinbase), ("Kraken", _kraken), ("Bitstamp", _bitstamp))


def bars() -> tuple[str | None, pd.DataFrame | None, list[str]]:
    """(source, 15-minute PAXG bars covering about the last 3 days, problems with the sources tried)."""
    def build():
        problems = []
        for name, fn in SOURCES:
            try:
                df = fn()
                if df is not None and len(df):
                    return name, df, problems
                problems.append(f"{name}: no data")
            except Exception as e:
                problems.append(f"{name}: {type(e).__name__}")
        return None, None, problems
    return cached("backup_bars", 300, build)


def window_move(df: pd.DataFrame | None, start: dt.datetime, end: dt.datetime) -> float | None:
    """Open of the first bar at/after start -> close of the last bar starting before end (as grading rule v1)."""
    if df is None or not len(df):
        return None
    seg = df[(df.index >= start) & (df.index < end)]
    if len(seg) < 2:
        return None
    return float(seg["Close"].iloc[-1]) / float(seg["Open"].iloc[0]) - 1


def gold_trading(now: dt.datetime) -> bool:
    """Is COMEX gold trading? Sunday 18:00 to Friday 17:00 ET, with a daily 17:00-18:00 break and exchange holidays."""
    import trading_calendar
    wd, t = now.weekday(), now.time()
    if wd == 5 or (wd == 6 and t < dt.time(18)) or (wd == 4 and t >= dt.time(17)):
        return False
    if dt.time(17) <= t < dt.time(18):
        return False
    trade_day = now.date() + dt.timedelta(days=1) if t >= dt.time(18) else now.date()
    return not trading_calendar.is_closed(trade_day)


def crosscheck(yahoo: pd.DataFrame | None, now: dt.datetime, hours: float = 2.0) -> dict:
    """Compare Yahoo's gold futures with the gold token: freshness, and the move over the last `hours`."""
    src, tok, problems = bars()
    out = {"checked_at": now.isoformat(), "source": f"{src} PAXG" if src else None}
    if tok is None:
        return dict(out, status="unavailable", note="backup sources unreachable: " + "; ".join(problems))
    ages = {}
    for name, df in (("yahoo", yahoo), ("backup", tok)):
        if df is not None and len(df):
            # minutes since the last bar ended (0 while that bar is still forming)
            ages[name] = max(0, round((now - (df.index[-1].to_pydatetime() + dt.timedelta(minutes=15))).total_seconds() / 60))
    out.update(yahoo_age_min=ages.get("yahoo"), backup_age_min=ages.get("backup"))
    trading = gold_trading(now)
    if trading and ages.get("backup", 999) <= 30 and ages.get("yahoo", 999) > LATE_MIN:
        return dict(out, status="yahoo late",
                    note=f"Gold is trading and the token has fresh prices, but Yahoo's last gold bar is "
                         f"{ages.get('yahoo', '?')} minutes old.")
    if yahoo is None or not len(yahoo):
        return dict(out, status="unavailable", note="no Yahoo gold bars to compare")
    end = min(yahoo.index[-1], tok.index[-1]) + pd.Timedelta(minutes=15)
    start = end - pd.Timedelta(hours=hours)
    ym, bm = window_move(yahoo, start, end), window_move(tok, start, end)
    if ym is None or bm is None:
        return dict(out, status="ok" if not trading else "unavailable",
                    note="market closed: nothing recent to compare" if not trading else "not enough recent bars")
    out.update(window_start=start.isoformat(), window_end=end.isoformat(),
               yahoo_move=round(ym, 5), backup_move=round(bm, 5))
    if abs(ym - bm) > AGREE:
        return dict(out, status="disagree",
                    note=f"Over the same {hours:g} hours Yahoo's gold moved {ym * 100:+.2f}% but the token moved "
                         f"{bm * 100:+.2f}%. One of them may have a bad price.")
    return dict(out, status="ok", note=f"Yahoo {ym * 100:+.2f}% vs token {bm * 100:+.2f}% over {hours:g} h")


def session_check(start: dt.datetime, end: dt.datetime, move: float, lean: str, outcome) -> dict | None:
    """For a graded session: the token's move over the same window, and whether it gives the same result under
    the same grading rule. Recorded next to the grade; it never changes the grade."""
    src, tok, _ = bars()
    bm = window_move(tok, start, end)
    if bm is None:
        return None
    return {"source": f"{src} PAXG", "move": round(bm, 5), "same_result": outcome(lean, bm) == outcome(lean, move),
            "gap": round(abs(bm - move), 5)}
