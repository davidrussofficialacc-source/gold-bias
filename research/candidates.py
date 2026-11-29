"""Compare a few pre-declared models on each half of the 2-year hourly data, separately.
Fixed weights (nothing tuned) except the overnight drift, which is tuned on one half and tested on the other."""
import math, sys
import numpy as np, pandas as pd
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.dirname(__import__("os").path.abspath(__file__))))
import backtest as bt, engine

def hit(s, r, lo=0.0):
    s, r = s.align(r, join="inner")
    m = (r.abs() >= bt.FLAT) & (s.abs() > max(lo, engine.LEAN_THRESHOLD))
    n = int(m.sum())
    if n == 0: return (None, 0)
    return ((np.sign(s[m]) == np.sign(r[m])).mean(), n)

def fmt(h):
    v, n = h
    return f"{'  —  ' if v is None else f'{v*100:5.1f}%'} n={n:<3} ±{(1.96*math.sqrt(.25/n)*100 if n else 0):4.1f}"

def ab(r):
    m = r.abs() >= bt.FLAT
    return ((r > 0) & m).sum() / m.sum()

def report(title, models, V, r):
    h = len(r) // 2
    halves = (("1st half", slice(0, h)), ("2nd half", slice(h, None)))
    print(f"\n{title}  ({len(r)} sessions; always-bullish: 1st {ab(r.iloc[:h])*100:.1f}%, 2nd {ab(r.iloc[h:])*100:.1f}%)")
    print(f"  {'model':<40}{'1st half':<22}{'2nd half':<22}{'strong |s|>=.5 1st':<22}{'strong 2nd':<22}")
    for name, w in models:
        s = bt.score(V, w) if isinstance(w, dict) else w(V)
        cells = [fmt(hit(s.iloc[sl], r.iloc[sl])) for _, sl in halves] + [fmt(hit(s.iloc[sl], r.iloc[sl], .5)) for _, sl in halves]
        print(f"  {name:<40}" + "".join(f"{c:<22}" for c in cells))

daily = bt.load_daily()
s2, extra, r2 = bt.ny_session_dataset(daily)
V2 = bt.vote_matrix(s2, extra).loc[r2.index]
s3, r3 = bt.overnight_dataset(daily)
V3 = bt.vote_matrix(s3).loc[r3.index]

report("NEW YORK 08:00-17:00", [
    ("app now (real,overnight,trend,dxy,rates)", engine.PROFILES["ny"]),
    ("N1 overnight move only", {"overnight": 1.0}),
    ("N2 overnight + trend", {"overnight": 1.0, "trend": 1.0}),
    ("N3 overnight x2 + trend", {"overnight": 2.0, "trend": 1.0}),
], V2, r2)

rev = {"dxy": -1.0, "rates": -1.0, "real": -1.0}
def with_drift(w, d):
    def f(V):
        cols = [k for k in V.columns if k in w]
        tw = sum(abs(w[k]) for k in cols) + d
        return (sum(V[k] * w[k] for k in cols) + d) / tw
    return f
report("OVERNIGHT 18:00-08:00", [
    ("app now (dxy,rates,real,gold_day reversed)", engine.PROFILES["overnight"]),
    ("O1 dxy,rates,real reversed", rev),
    ("O2 O1 + drift 0.5", with_drift(rev, 0.5)),
    ("O3 O1 + drift 1.0", with_drift(rev, 1.0)),
    ("O4 O1 + drift 1.5", with_drift(rev, 1.5)),
], V3, r3)

# Drift chosen on one half, tested on the other (honest version of O2-O4)
h = len(r3) // 2
for tune, test in ((slice(0, h), slice(h, None)), (slice(h, None), slice(0, h))):
    best = max((0, .5, 1, 1.5, 2), key=lambda d: hit(with_drift(rev, d)(V3.iloc[tune]), r3.iloc[tune])[0] or 0)
    print(f"  drift tuned on {'1st' if tune.start == 0 else '2nd'} half = {best} -> other half {fmt(hit(with_drift(rev, best)(V3.iloc[test]), r3.iloc[test]))}"
          f"  strong {fmt(hit(with_drift(rev, best)(V3.iloc[test]), r3.iloc[test], .5))}")

# How often each overnight model is 'strong'
for name, f in (("O1", lambda V: bt.score(V, rev)), ("O3", with_drift(rev, 1.0))):
    s = f(V3)
    print(f"  {name}: strong on {(s.abs() >= .5).mean()*100:.0f}% of nights, bullish {(s > engine.LEAN_THRESHOLD).mean()*100:.0f}%, bearish {(s < -engine.LEAN_THRESHOLD).mean()*100:.0f}%")
for name, w in (("app", engine.PROFILES["ny"]), ("N1", {"overnight": 1.0}), ("N2", {"overnight": 1.0, "trend": 1.0})):
    s = bt.score(V2, w)
    print(f"  NY {name}: strong on {(s.abs() >= .5).mean()*100:.0f}% of days, bullish {(s > engine.LEAN_THRESHOLD).mean()*100:.0f}%, bearish {(s < -engine.LEAN_THRESHOLD).mean()*100:.0f}%")
