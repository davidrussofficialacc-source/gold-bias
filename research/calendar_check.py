"""Check trading_calendar.py against real data: hourly GC bars per trade date (18:00 ET the evening before to
17:00 ET) for the last ~2 years. Closed days should have no bars; short days clearly fewer than normal."""
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pandas as pd
import yfinance as yf

import trading_calendar as tc
from data import ET

h = yf.Ticker("GC=F").history(period="730d", interval="1h").dropna(subset=["Close"])
h.index = h.index.tz_convert(ET)
first, last = h.index[0].date() + dt.timedelta(days=2), h.index[-1].date() - dt.timedelta(days=1)


def bars(trade_day: dt.date) -> tuple[int, str]:
    prev = trade_day - dt.timedelta(days=3 if trade_day.weekday() == 0 else 1)
    s = pd.Timestamp(prev, tz=ET) + pd.Timedelta(hours=18)
    e = pd.Timestamp(trade_day, tz=ET) + pd.Timedelta(hours=17)
    seg = h[(h.index >= s) & (h.index < e)]
    return len(seg), (seg.index[-1].strftime("%H:%M") if len(seg) else "-")


normal = [bars(d)[0] for d in pd.date_range(first, last, freq="B").date if tc.status(d)[0] == "open"]
print(f"normal trade dates: median {pd.Series(normal).median():.0f} bars, min {min(normal)}")
low = sorted((n, d) for d, n in ((d, bars(d)[0]) for d in pd.date_range(first, last, freq="B").date
                                  if tc.status(d)[0] == "open"))[:6]
print("fewest bars on days the calendar calls normal:", [(str(d), n) for n, d in low])
bad = 0
for d in pd.date_range(first, last, freq="B").date:
    st, name = tc.status(d)
    if st == "open":
        continue
    n, end = bars(d)
    # short: fewer bars than normal, or trading stopped by mid-afternoon (normal days run past 16:00)
    if st == "closed":
        verdict = "ok" if n == 0 else "MISMATCH"
    elif n == 0:
        verdict = "no data (Yahoo gap)"
    else:
        verdict = "ok" if (n < 0.8 * pd.Series(normal).median() or end <= "14:30" or end >= "18:00") else "MISMATCH"
    bad += verdict == "MISMATCH"
    print(f"{d} {d:%a} {st:<6} {name:<26} bars {n:>2} last bar {end}  {verdict}")
print("mismatches:", bad)
