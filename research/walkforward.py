"""Honest check of the NY and overnight models: choose weights on one half, test on the other half.
Weight rule mirrors how the app's profiles were built: keep factors with |t| >= 1.0 in the tuning half,
weight by their correlation (sign included, so a factor can be flipped)."""
import math, sys
import numpy as np, pandas as pd
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.dirname(__import__("os").path.abspath(__file__))))
import backtest as bt, engine

def pick(V, r):
    fs = bt.factor_stats(V, r)
    w = {k: fs[k]["ic"] for k in V.columns if abs(fs[k]["t"]) >= 1.0}
    tot = sum(abs(x) for x in w.values()) or 1
    return {k: round(v / tot * 10, 2) for k, v in w.items()}

def line(name, r):
    hr, ab, ci = r["hit_rate"], r["always_bullish_hit_rate"], r["hit_rate_ci95"]
    print(f"  {name:<34} hit {hr*100:5.1f}% ±{ci*100:.1f}   always-bullish {ab*100:5.1f}%   edge {(hr-ab)*100:+5.1f} pts   calls {r['calls']}")

def buckets(s, r, title):
    s, r = s.align(r, join="inner")
    m = r.abs() >= bt.FLAT
    print(f"  {title}: hit rate by |score| (how strong the gauge reads)")
    for lo, hi in ((0.15, 0.3), (0.3, 0.5), (0.5, 2)):
        sel = (s.abs() >= lo) & (s.abs() < hi) & m
        if sel.sum() < 10: continue
        hit = (np.sign(s[sel]) == np.sign(r[sel])).mean()
        print(f"    |score| {lo:.2f}-{hi if hi < 2 else 'max'}: {hit*100:5.1f}%  ({int(sel.sum())} calls, ±{1.96*math.sqrt(.25/sel.sum())*100:.1f})")

daily = bt.load_daily()
s2, extra, r2 = bt.ny_session_dataset(daily)
V2 = bt.vote_matrix(s2, extra).loc[r2.index]
s3, r3 = bt.overnight_dataset(daily)
V3 = bt.vote_matrix(s3).loc[r3.index]

for label, V, r, app in (("NEW YORK", V2, r2, engine.PROFILES["ny"]), ("OVERNIGHT", V3, r3, engine.PROFILES["overnight"])):
    h = len(r) // 2
    A, B = slice(0, h), slice(h, None)
    print(f"\n{label}  {r.index[0].date()} → {r.index[-1].date()}  ({len(r)} sessions)")
    wA, wB = pick(V.iloc[A], r.iloc[A]), pick(V.iloc[B], r.iloc[B])
    rAB = bt.evaluate(bt.score(V.iloc[B], wA), r.iloc[B])
    rBA = bt.evaluate(bt.score(V.iloc[A], wB), r.iloc[A])
    line("tuned 1st half -> tested 2nd half", rAB)
    line("tuned 2nd half -> tested 1st half", rBA)
    w = rAB["wins"] + rBA["wins"]; l = rAB["losses"] + rBA["losses"]
    abw = rAB["always_bullish_hit_rate"] * (rAB["wins"] + rAB["losses"]) + rBA["always_bullish_hit_rate"] * (rBA["wins"] + rBA["losses"])
    print(f"  => OUT-OF-SAMPLE combined: {w/(w+l)*100:.1f}% ±{1.96*math.sqrt(.25/(w+l))*100:.1f} over {w+l} graded calls "
          f"(always-bullish {abw/(w+l)*100:.1f}%)")
    print(f"     weights from 1st half: {wA}")
    print(f"     weights from 2nd half: {wB}")
    line("app's current weights (in-sample)", bt.evaluate(bt.score(V, app), r))
    oos = pd.concat([bt.score(V.iloc[B], wA), bt.score(V.iloc[A], wB)]).sort_index()
    buckets(oos, r, "out-of-sample")
