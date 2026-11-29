"""When gold breaks out of the expected range mid-session (first hourly close beyond it), what happens by the session's end?"""
import sys, math
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.dirname(__import__("os").path.abspath(__file__))))
import numpy as np, pandas as pd, yfinance as yf
import backtest as B, ranges
from data import ET

h = B._hourly_et("GC=F")
g = yf.Ticker("^GVZ").history(start="2024-01-01", interval="1d")["Close"].dropna()
g.index = pd.to_datetime(g.index.date)
for kind in ("ny", "overnight", "asia"):
    mv = ranges.session_moves(h, g, kind)
    rows = []
    for i in range(60, len(mv)):
        d = mv.index[i]
        k = ranges.fit_k(mv["z"].iloc[:i])
        if kind == "ny":
            s0 = pd.Timestamp(d.date(), tz=ET) + pd.Timedelta(hours=8); s1 = s0 + pd.Timedelta(hours=9)
        else:
            s0 = pd.Timestamp(d.date(), tz=ET) + pd.Timedelta(hours=18); s1 = s0 + pd.Timedelta(hours=ranges.HOURS[kind])
        seg = h[(h.index >= s0) & (h.index < s1)]
        o = float(seg["Open"].iloc[0]); half = k * o * ranges.sigma_frac(mv["gvz"].iloc[i], kind)
        fin = float(seg["Close"].iloc[-1])
        for j in range(len(seg) - 1):                   # a break before the last bar (something left to trade)
            c = float(seg["Close"].iloc[j])
            if abs(c - o) > half:
                sgn = 1 if c > o else -1
                rows.append({"cont": (fin - c) * sgn, "outside_end": abs(fin - o) > half,
                             "back_inside": abs(fin - o) <= half, "left": len(seg) - 1 - j, "half": half,
                             "beyond_extra": (fin - c) * sgn / half})
                break
    R = pd.DataFrame(rows)
    n = len(R)
    print(f"\n{kind}: {len(mv) - 60} sessions, a break before the last hour in {n} ({n / (len(mv) - 60):.0%})")
    if n:
        moved = R["cont"].abs() > 0
        print(f"  after the break, gold kept going the same way by the close: {(R['cont'] > 0).mean():.0%}"
              f"  (median further move {R['cont'].median():+.1f} pts, mean {R['cont'].mean():+.1f})")
        print(f"  closed outside the range: {R['outside_end'].mean():.0%}, back inside: {R['back_inside'].mean():.0%}")
        hh = n // 2
        print(f"  halves: kept going {(R['cont'].iloc[:hh] > 0).mean():.0%} / {(R['cont'].iloc[hh:] > 0).mean():.0%};"
              f" closed outside {R['outside_end'].iloc[:hh].mean():.0%} / {R['outside_end'].iloc[hh:].mean():.0%}")
