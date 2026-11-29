"""Does the weekend move of gold-backed tokens (PAXG, XAUT; trade 24/7) predict gold's Sunday reopen?
Target = graded window: GC last price before Fri 17:00 ET -> last price before Sun 19:00 ET."""
import math, sys
import numpy as np, pandas as pd, yfinance as yf
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.dirname(__import__("os").path.abspath(__file__))))
import backtest as bt
from data import ET

def hourly(t):
    h = yf.Ticker(t).history(period="730d", interval="1h", auto_adjust=False).dropna(subset=["Close"])
    h.index = h.index.tz_convert(ET)
    return h

gc = hourly("GC=F")
tok = {t: hourly(t) for t in ("PAXG-USD", "XAUT-USD", "BTC-USD")}
for t, h in tok.items():
    print(f"{t}: {len(h)} hourly bars {h.index[0].date()} -> {h.index[-1].date()}")

def last_before(h, ts):
    x = h[h.index < ts]
    return float(x["Close"].iloc[-1]) if len(x) and (ts - x.index[-1]) < pd.Timedelta(hours=3) else None

rows = []
fridays = sorted({d for d in gc.index.normalize().unique() if d.weekday() == 4})
for fri in fridays:
    f17 = fri + pd.Timedelta(hours=17)
    sun = fri + pd.Timedelta(days=2)
    g0 = last_before(gc, f17)
    z = gc[(gc.index >= sun + pd.Timedelta(hours=18)) & (gc.index < sun + pd.Timedelta(hours=19))]
    if g0 is None or not len(z):
        continue
    row = {"date": fri.date(), "target": float(z["Close"].iloc[-1]) / g0 - 1,
           "open_gap": float(z["Open"].iloc[0]) / g0 - 1}
    for t, h in tok.items():
        a = last_before(h, f17)
        for lab, hh, mm in (("10", 10, 0), ("1730", 17, 30)):
            b = last_before(h, sun + pd.Timedelta(hours=hh, minutes=mm))
            row[f"{t[:4]}_{lab}"] = (b / a - 1) if (a and b) else np.nan
    rows.append(row)
D = pd.DataFrame(rows).set_index("date")
print(f"\n{len(D)} weekends with a graded window; gold up after {(D.target > 0).mean()*100:.1f}%")

def test(col, r=D["target"], min_move=0.0):
    x = D[col]; ok = x.notna() & (r.abs() >= bt.FLAT) & (x.abs() >= min_move)
    if ok.sum() < 10: return None
    hit = (np.sign(x[ok]) == np.sign(r[ok])).mean()
    ic = np.corrcoef(x[ok], r[ok])[0, 1]
    n = int(ok.sum()); h = n // 2
    idx = x[ok].index
    h1 = (np.sign(x[ok].iloc[:h]) == np.sign(r[ok].iloc[:h])).mean(); h2 = (np.sign(x[ok].iloc[h:]) == np.sign(r[ok].iloc[h:])).mean()
    return hit, n, ic, h1, h2

print(f"\n{'predictor (weekend move)':<26}{'hit':>8}{'n':>5}{'±':>7}{'corr':>8}{'1st half':>10}{'2nd half':>10}")
for col in [c for c in D.columns if c not in ("target", "open_gap")]:
    for mm in (0.0, 0.002):
        res = test(col, min_move=mm)
        if res:
            hit, n, ic, h1, h2 = res
            print(f"{col + (' |x|>=0.2%' if mm else ''):<26}{hit*100:7.1f}%{n:>5}{1.96*math.sqrt(.25/n)*100:6.1f}{ic:+8.3f}{h1*100:9.1f}%{h2*100:9.1f}%")
# size: does the token move predict the gap size?
for col in ("PAXG_1730", "XAUT_1730"):
    ok = D[col].notna()
    print(f"corr(|{col}|, |target|) = {np.corrcoef(D.loc[ok, col].abs(), D.loc[ok, 'target'].abs())[0,1]:+.3f};  "
          f"slope target~token = {np.polyfit(D.loc[ok, col], D.loc[ok, 'target'], 1)[0]:.2f}")
D.to_pickle(r"D:\tools\tmp\paxg_weekends.pkl")
