"""Sunday gap: build weekend datasets and test the factors the app's Sunday call uses."""
import math, sys
import numpy as np, pandas as pd, yfinance as yf
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.dirname(__import__("os").path.abspath(__file__))))
import backtest as bt, engine
from data import ET

daily = bt.load_daily()
snaps = dict(bt.snaps_from_daily(daily))
g = yf.Ticker("GC=F").history(start=bt.START, interval="1d", auto_adjust=False)
g.index = pd.to_datetime(g.index.date)
g = g[~g.index.duplicated(keep="last")]
btc = yf.Ticker("BTC-USD").history(start="2014-01-01", interval="1d", auto_adjust=False)["Close"]
btc.index = pd.to_datetime(btc.index.date)

# ---- long dataset: Friday close -> Monday bar open (= Sunday 18:00 ET reopen)
rows = []
days = list(g.index)
for i, d in enumerate(days[:-1]):
    if d.weekday() != 4: continue
    m = days[i + 1]
    if m.weekday() != 0 or (m - d).days != 3: continue        # skip holiday weekends
    if d not in snaps: continue
    s = snaps[d]
    gap = float(g.loc[m, "Open"]) / float(g.loc[d, "Close"]) - 1
    sat = d + pd.Timedelta(days=1)
    b = float(btc.loc[sat] / btc.loc[d] - 1) if (d in btc.index and sat in btc.index) else np.nan
    vs = {v["key"]: v["value"] for v in engine.macro_votes(s, {}) if v["key"] in ("trend", "momentum")}
    vs["friday"] = engine.clamp(s["gold"]["chg1"] / 0.012)
    vs["btc"] = engine.clamp(b / 0.04) if not np.isnan(b) else 0.0
    vs["has_btc"] = not np.isnan(b)
    rows.append({"date": d, "gap": gap, **vs})
L = pd.DataFrame(rows).set_index("date")
print(f"LONG: {len(L)} weekends {L.index[0].date()} -> {L.index[-1].date()}; with BTC from {L[L.has_btc].index[0].date()}")

# ---- exact check on hourly: Fri 17:00 -> Sun 19:00, and agreement with the daily-open proxy
h = yf.Ticker("GC=F").history(period="730d", interval="1h", auto_adjust=False).dropna(subset=["Close"])
h.index = h.index.tz_convert(ET)
agree, exact = [], {}
for d in L.index:
    fri = pd.Timestamp(d.date(), tz=ET)
    a = h[(h.index < fri + pd.Timedelta(hours=17)) & (h.index >= fri)]
    sun = fri + pd.Timedelta(days=2)
    b = h[(h.index >= sun + pd.Timedelta(hours=18)) & (h.index < sun + pd.Timedelta(hours=19))]
    if len(a) and len(b):
        r = float(b["Close"].iloc[-1]) / float(a["Close"].iloc[-1]) - 1
        exact[d] = r
        if abs(r) >= bt.FLAT and abs(L.loc[d, "gap"]) >= bt.FLAT:
            agree.append(np.sign(r) == np.sign(L.loc[d, "gap"]))
E = pd.Series(exact)
print(f"HOURLY exact window: {len(E)} weekends; daily-open proxy agrees on direction {np.mean(agree)*100:.0f}% of the time")

def stats(V, r, label):
    V, r = V.align(r, join="inner", axis=0)
    m = r.abs() >= bt.FLAT
    print(f"\n{label}: {len(r)} weekends, gold up after {((r > 0) & m).sum() / m.sum() * 100:.1f}% (always-bullish)")
    for k in ("trend", "momentum", "friday", "btc"):
        v = V[k]; act = (v.abs() >= .2) & m
        ic = np.corrcoef(v, r)[0, 1] if v.std() > 0 else 0
        print(f"  {k:<9} IC {ic:+.3f} t {ic*math.sqrt(len(v)):+.1f}  hit when active {(np.sign(v[act]) == np.sign(r[act])).mean()*100:5.1f}% ({int(act.sum())})")

def ev(V, r, w, label):
    V, r = V.align(r, join="inner", axis=0)
    s = bt.score(V, w); h2 = len(r) // 2
    out = []
    for sl in (slice(0, h2), slice(h2, None)):
        ss, rr = s.iloc[sl], r.iloc[sl]
        m = (rr.abs() >= bt.FLAT) & (ss.abs() > engine.LEAN_THRESHOLD)
        mv = rr.abs() >= bt.FLAT
        out.append(f"{(np.sign(ss[m]) == np.sign(rr[m])).mean()*100:5.1f}% n={int(m.sum()):<3} (AB {((rr > 0) & mv).sum()/mv.sum()*100:.1f}%)")
    strong = (s.abs() >= .5) & (r.abs() >= bt.FLAT)
    sh = (np.sign(s[strong]) == np.sign(r[strong])).mean() * 100 if strong.any() else float("nan")
    print(f"  {label:<32} 1st half {out[0]}   2nd half {out[1]}   strong {sh:.1f}% ({int(strong.sum())})")

stats(L, L["gap"], "LONG (all, BTC=0 before 2014)")
stats(L[L.has_btc], L[L.has_btc]["gap"], "LONG since BTC data")
stats(L.loc[E.index], E, "HOURLY exact window")

cands = [("app now (trend1.5 mom1 fri1 btc.75)", {"trend": 1.5, "momentum": 1.0, "friday": 1.0, "btc": 0.75}),
         ("friday close only", {"friday": 1.0}),
         ("trend only", {"trend": 1.0}),
         ("friday + trend", {"friday": 1.0, "trend": 1.0}),
         ("friday reversed", {"friday": -1.0}),
         ("btc only", {"btc": 1.0})]
for title, V, r in (("LONG 2010-2026", L, L["gap"]), ("LONG since BTC", L[L.has_btc], L[L.has_btc]["gap"]), ("HOURLY exact", L.loc[E.index], E)):
    print(f"\n{title}")
    for name, w in cands: ev(V, r, w, name)
L.to_pickle(r"D:\tools\tmp\sunday_long.pkl"); E.to_pickle(r"D:\tools\tmp\sunday_exact.pkl")
