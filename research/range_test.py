"""Calibrate a per-session expected range: half-width = k * price * GVZ * sqrt(hours / (252*23)).
k is fitted on the first half (70% of session closes inside), checked on the second half.
Compared with a fixed-% range (no volatility scaling)."""
import sys, math
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.dirname(__import__("os").path.abspath(__file__))))
import numpy as np, pandas as pd, yfinance as yf
import backtest as B

daily = B.load_daily()
gvz = yf.Ticker("^GVZ").history(start="2023-01-01", interval="1d")["Close"].dropna()
gvz.index = pd.to_datetime(gvz.index.date)
print("GVZ", gvz.index[0].date(), "->", gvz.index[-1].date(), "last", round(gvz.iloc[-1], 1))

_, _, r_ny = B.ny_session_dataset(daily)
_, r_on = B.overnight_dataset(daily)
_, r_as = B.overnight_dataset(daily, hours=8, min_bars=5)
TARGET = 0.70
for name, r, hours, lag in (("ny", r_ny, 8 + 2 / 3, 1), ("overnight", r_on, 14, 0), ("asia", r_as, 8, 0)):
    g = pd.Series({d: gvz.asof(d - pd.Timedelta(days=lag)) for d in r.index}).dropna()
    r = r.loc[g.index]
    sig = g / 100 * math.sqrt(hours / (252 * 23))
    z = r.abs() / sig
    h = len(r) // 2
    k = float(z.iloc[:h].quantile(TARGET))
    fixed = float(r.abs().iloc[:h].quantile(TARGET))
    cov2 = float((z.iloc[h:] <= k).mean())
    covf = float((r.abs().iloc[h:] <= fixed).mean())
    kall = float(z.quantile(TARGET))
    # coverage by GVZ regime (second half), to see if scaling keeps it steady
    hi = g.iloc[h:] > g.iloc[h:].median()
    print(f"\n{name}: {len(r)} sessions, GVZ-scaled k={k:.2f} (all-data k={kall:.2f})")
    print(f"  2nd-half coverage: GVZ-scaled {cov2:.1%}  (high-vol days {(z.iloc[h:][hi] <= k).mean():.1%}, calm {(z.iloc[h:][~hi] <= k).mean():.1%})")
    print(f"                     fixed ±{fixed*100:.2f}%  {covf:.1%}  (high-vol {(r.abs().iloc[h:][hi] <= fixed).mean():.1%}, calm {(r.abs().iloc[h:][~hi] <= fixed).mean():.1%})")
    print(f"  typical half-width now (GVZ {gvz.iloc[-1]:.1f}, gold 2650): ±{k * gvz.iloc[-1] / 100 * math.sqrt(hours / (252*23)) * 2650:.1f} pts")
    print(f"  per half k: {z.iloc[:h].quantile(TARGET):.2f} / {z.iloc[h:].quantile(TARGET):.2f}")
