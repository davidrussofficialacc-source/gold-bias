"""London session (02:00 -> 08:00 ET) test: which pre-declared models beat always-bullish in both halves?"""
import sys, math
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.dirname(__import__("os").path.abspath(__file__))))
import numpy as np, pandas as pd
import backtest as B, engine
from data import ET

daily = B.load_daily()
snap_map = dict(B.snaps_from_daily(daily))
h = B._hourly_et("GC=F")
first = h.index[0].tz_localize(None).normalize()
rows, rets = [], {}
for d in sorted(snap_map):
    if d < first or d.weekday() > 4:
        continue
    eve = d + pd.Timedelta(days=2 if d.weekday() == 4 else 0)       # Friday close -> Sunday evening Asia
    a0 = pd.Timestamp(eve.date(), tz=ET) + pd.Timedelta(hours=18)
    l0 = a0 + pd.Timedelta(hours=8)                                   # 02:00 ET
    asia = h[(h.index >= a0) & (h.index < l0)]
    lon = h[(h.index >= l0) & (h.index < l0 + pd.Timedelta(hours=6))]
    if len(asia) < 5 or len(lon) < 5 or lon.index[0] != l0:
        continue
    am = float(asia["Close"].iloc[-1]) / float(asia["Open"].iloc[0]) - 1
    key = l0.tz_localize(None).normalize()
    vs = {v["key"]: v["value"] for v in engine.macro_votes(snap_map[d], {})}
    vs["asia"] = engine.clamp(am / 0.004)
    vs["drift"] = 1.0
    rows.append(dict(vs, date=key))
    rets[key] = float(lon["Close"].iloc[-1]) / float(lon["Open"].iloc[0]) - 1
V = pd.DataFrame(rows).set_index("date").fillna(0.0)
r = pd.Series(rets)
print(f"London 02:00-08:00 ET  {r.index[0].date()} -> {r.index[-1].date()}  ({len(r)} sessions)")
half = len(r) // 2
mv = r.abs() >= B.FLAT
ab = lambda rr: ((rr > 0) & (rr.abs() >= B.FLAT)).sum() / (rr.abs() >= B.FLAT).sum()
print(f"always bullish: all {ab(r):.3f}  halves {ab(r.iloc[:half]):.3f} / {ab(r.iloc[half:]):.3f}   median |move| {r.abs().median()*100:.2f}%")

print("\nfactor ICs (all / 1st half / 2nd half):")
for k in V.columns:
    if k == "drift":
        continue
    f = [B.factor_stats(V[[k]].iloc[s], r.iloc[s])[k] for s in (slice(None), slice(0, half), slice(half, None))]
    print(f"  {k:<10} " + "  ".join(f"IC {x['ic']:+.3f} t {x['t']:+.1f} hit {x['hit_rate_when_active']:.3f}" for x in f))

CANDIDATES = {
    "asia continuation":           {"asia": 1.0},
    "asia reversal":               {"asia": -1.0},
    "macro reversed":              {"dxy": -1.0, "rates": -1.0, "real": -1.0},
    "macro normal":                {"dxy": 1.0, "rates": 1.0, "real": 1.0},
    "macro reversed + drift":      {"dxy": -1.0, "rates": -1.0, "real": -1.0, "drift": 1.0},
    "trend":                       {"trend": 1.0},
    "asia cont + trend":           {"asia": 1.0, "trend": 1.0},
    "asia rev + macro reversed":   {"asia": -1.0, "dxy": -1.0, "rates": -1.0, "real": -1.0},
    "asia cont + macro reversed":  {"asia": 1.0, "dxy": -1.0, "rates": -1.0, "real": -1.0},
}
print("\ncandidate models: hit (n)  all | 1st | 2nd   strong   vs always-bullish on same calls")
for name, w in CANDIDATES.items():
    s = B.score(V, w)
    b = [B.bucket(s.iloc[sl], r.iloc[sl], 0, 9) for sl in (slice(None), slice(0, half), slice(half, None))]
    st = B.bucket(s, r, engine.STRONG, 9)
    p = lambda x: "  —  " if x["hit"] is None else f"{x['hit']*100:.1f}%({x['n']})"
    beats = all(x["hit"] is not None and x["hit"] > a for x, a in zip(b[1:], (ab(r.iloc[:half]), ab(r.iloc[half:]))))
    print(f"  {name:<28} {p(b[0])} | {p(b[1])} | {p(b[2])}   strong {p(st)}   {'PASSES both halves' if beats else ''}")
V.assign(ret=r).to_pickle(__import__("os").path.join(__import__("os").path.dirname(__file__), "london.pkl"))
