"""New NY signals + Asia/London as separate windows. Rule: a signal counts only if its correlation has the
same sign and |t| >= 1 in BOTH halves; models are equal-weight combos of signals that pass."""
import math, sys
import numpy as np, pandas as pd, yfinance as yf
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.dirname(__import__("os").path.abspath(__file__))))
import backtest as bt, engine
from data import ET

def hourly(t):
    h = yf.Ticker(t).history(period="730d", interval="1h", auto_adjust=False).dropna(subset=["Close"])
    h.index = h.index.tz_convert(ET); return h
H = {k: hourly(t) for k, t in (("gc", "GC=F"), ("si", "SI=F"), ("dx", "DX-Y.NYB"), ("tnx", "^TNX"))}
for k, h in H.items(): print(k, len(h), h.index[0].date(), "->", h.index[-1].date())

def px(k, ts, side):
    h = H[k]
    if side == "before":
        x = h[(h.index < ts) & (h.index >= ts - pd.Timedelta(hours=4))]
        return float(x["Close"].iloc[-1]) if len(x) else None
    x = h[(h.index >= ts) & (h.index < ts + pd.Timedelta(hours=2))]
    return float(x["Open"].iloc[0]) if len(x) else None

def mv(k, a, b):
    p, q = px(k, a, "after"), px(k, b, "before")
    return (q / p - 1) if p and q else np.nan

daily = bt.load_daily()
snaps = dict(bt.snaps_from_daily(daily))
ddays = list(daily.index)
rows = []
for d in sorted({x.normalize() for x in H["gc"].index if x.weekday() < 5}):
    prevs = [x for x in ddays if x.date() < d.date()]
    if not prevs or prevs[-1] not in snaps: continue
    pdy = prevs[-1]
    ev = pd.Timestamp(pdy.date(), tz=ET) + pd.Timedelta(hours=18)            # prior evening 18:00
    t2, t8, t820, t17 = (d + pd.Timedelta(hours=h) for h in (2, 8, 8 + 1/3, 17))
    snap = snaps[pdy]
    mv_votes = {v["key"]: v["value"] for v in engine.macro_votes(snap, {})}
    r = {"date": d,
         # targets
         "ny": mv("gc", t8, t17), "asia": mv("gc", ev, t2), "london": mv("gc", t2, t8), "overnight": mv("gc", ev, t8),
         # info known before NY (07:45)
         "on_gc": mv("gc", ev, t8), "asia_gc": mv("gc", ev, t2), "london_gc": mv("gc", t2, t8),
         "on_dx": mv("dx", ev, t8), "on_si": mv("si", ev, t8), "on_tnx": (lambda a, b: (b - a) if a and b else np.nan)(px("tnx", ev, "after"), px("tnx", t8, "before")),
         "prev_ny": mv("gc", pd.Timestamp(pdy.date(), tz=ET) + pd.Timedelta(hours=8), pd.Timestamp(pdy.date(), tz=ET) + pd.Timedelta(hours=17)),
         **{f"v_{k}": v for k, v in mv_votes.items()}}
    rows.append(r)
D = pd.DataFrame(rows).set_index("date")
print(f"\n{len(D)} weekdays")

def ic_halves(x, y):
    ok = x.notna() & y.notna(); x, y = x[ok], y[ok]; h = len(x) // 2
    out = []
    for xs, ys in ((x.iloc[:h], y.iloc[:h]), (x.iloc[h:], y.iloc[h:])):
        c = np.corrcoef(xs, ys)[0, 1] if xs.std() > 0 else 0
        out.append((c, c * math.sqrt(len(xs))))
    return out, len(x)

def show_ics(target, feats):
    print(f"\nSignals for {target.upper()} (correlation, t) per half:")
    passed = []
    for f, sign_note in feats:
        (a, b), n = ic_halves(D[f], D[target])
        ok = np.sign(a[0]) == np.sign(b[0]) and abs(a[1]) >= 1 and abs(b[1]) >= 1
        if ok: passed.append((f, np.sign(a[0])))
        print(f"  {f:<12} 1st {a[0]:+.3f} (t {a[1]:+.1f})   2nd {b[0]:+.3f} (t {b[1]:+.1f})   n={n}  {'PASS' if ok else ''} {sign_note}")
    return passed

def hit(s, y, lo=0.0):
    ok = s.notna() & y.notna() & (y.abs() >= bt.FLAT) & (s.abs() > engine.LEAN_THRESHOLD) & (s.abs() >= lo)
    s, y = s[ok], y[ok]; h = len(s) // 2
    f = lambda a, b: (np.sign(a) == np.sign(b)).mean() * 100
    return f"{f(s, y):5.1f}% n={len(s):<3} halves {f(s.iloc[:h], y.iloc[:h]):.0f}%/{f(s.iloc[h:], y.iloc[h:]):.0f}%"

def ab(y):
    y = y[y.abs() >= bt.FLAT]; h = len(y) // 2
    return f"always-bullish {(y > 0).mean()*100:.1f}% (halves {(y.iloc[:h] > 0).mean()*100:.0f}%/{(y.iloc[h:] > 0).mean()*100:.0f}%)"

# scaled features (same scales as the app's votes)
D["f_on"] = (D["on_gc"] / 0.006).clip(-1, 1); D["f_asia"] = (D["asia_gc"] / 0.004).clip(-1, 1); D["f_lon"] = (D["london_gc"] / 0.004).clip(-1, 1)
D["f_dx"] = (-D["on_dx"] / 0.003).clip(-1, 1); D["f_si"] = (D["on_si"] / 0.01).clip(-1, 1); D["f_tnx"] = (-D["on_tnx"] / 0.05).clip(-1, 1)
D["f_prevny"] = (D["prev_ny"] / 0.008).clip(-1, 1); D["f_trend"] = D["v_trend"]

passed = show_ics("ny", [("f_on", ""), ("f_asia", ""), ("f_lon", ""), ("f_trend", ""), ("f_dx", "(dollar down = +)"),
                         ("f_si", ""), ("f_tnx", "(yield down = +)"), ("f_prevny", "")])
print(f"\nNY models  ({ab(D['ny'])})")
base = (D["f_on"] + D["f_trend"]) / 2
print(f"  current: overnight + trend              {hit(base, D['ny'])}   strong {hit(base, D['ny'], .5)}")
for extra in [f for f, _ in passed if f not in ("f_on", "f_trend")]:
    s = (D["f_on"] + D["f_trend"] + D[extra].fillna(0)) / 3
    print(f"  + {extra:<36} {hit(s, D['ny'])}   strong {hit(s, D['ny'], .5)}")
s = (D["f_lon"] + D["f_trend"]) / 2
print(f"  London move + trend (instead of overnight) {hit(s, D['ny'])}   strong {hit(s, D['ny'], .5)}")

# Asia / London as their own windows
for tgt, extra_feats in (("asia", []), ("london", [("f_asia", "Asia move so far")])):
    feats = [(f"v_{k}", "") for k in ("dxy", "rates", "real", "trend", "momentum", "vix", "equities", "silver")] + extra_feats
    p = show_ics(tgt, feats)
    print(f"  {tgt} {ab(D[tgt])}")
    rev = (-D["v_dxy"] - D["v_rates"] - D["v_real"] + 1.0) / 4                     # the app's overnight model incl. drift
    print(f"  overnight model applied to {tgt:<7} {hit(rev, D[tgt])}   strong {hit(rev, D[tgt], .5)}")
    if tgt == "london":
        s = D["f_asia"]
        print(f"  Asia move continues into London        {hit(s, D[tgt])}   strong {hit(s, D[tgt], .5)}")
print(f"\noverall overnight window  {ab(D['overnight'])}")
D.to_pickle(r"D:\tools\tmp\ny_asia.pkl")
