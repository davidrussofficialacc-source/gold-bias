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
    z = r.abs() / (g / 100 * math.sqrt(hours / (252 * 23)))
    for win in (60, 120, 250, 10**6):
        cov = [z.iloc[i] <= z.iloc[max(0, i - win):i].quantile(TARGET) for i in range(120, len(z))]
        covr = np.array(cov); h = len(covr) // 2
        print(f"{name:<10} trailing {str(win) if win < 10**6 else "all":>4}: walk-forward coverage {covr.mean():.1%}  (halves {covr[:h].mean():.1%} / {covr[h:].mean():.1%})")
    print(f"{name:<10} k from last 120: {z.iloc[-120:].quantile(TARGET):.2f}")


