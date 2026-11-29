import math, sys
import numpy as np, pandas as pd, yfinance as yf
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.dirname(__import__("os").path.abspath(__file__))))
import backtest as bt

D = pd.read_pickle(r"D:\tools\tmp\paxg_weekends.pkl")
for lab in ("10", "1730"):
    D[f"TOK_{lab}"] = D[[f"PAXG_{lab}", f"XAUT_{lab}"]].mean(axis=1)
r = D["target"]
print("hourly, both tokens averaged:")
for col in ("TOK_10", "TOK_1730"):
    for lo, hi, name in ((0, 9, "all"), (0.0005, 0.002, "weak 0.05-0.2%"), (0.002, 9, "strong >=0.2%")):
        x = D[col]; ok = x.notna() & (r.abs() >= bt.FLAT) & (x.abs() >= lo) & (x.abs() < hi)
        n = int(ok.sum()); h = n // 2
        hit = (np.sign(x[ok]) == np.sign(r[ok])).mean()
        h1 = (np.sign(x[ok].iloc[:h]) == np.sign(r[ok].iloc[:h])).mean(); h2 = (np.sign(x[ok].iloc[h:]) == np.sign(r[ok].iloc[h:])).mean()
        print(f"  {col:<9} {name:<15} {hit*100:5.1f}% n={n:<3} ±{1.96*math.sqrt(.25/max(n,1))*100:4.1f}  halves {h1*100:.0f}% / {h2*100:.0f}%")
ok = D["TOK_1730"].notna()
print(f"  gap size: slope {np.polyfit(D.loc[ok,'TOK_1730'], r[ok], 1)[0]:.2f}, median |error| using token move as the forecast: "
      f"{(r[ok] - D.loc[ok,'TOK_1730']).abs().median()*100:.2f}% vs {r[ok].abs().median()*100:.2f}% for 'no gap'")

# long check: daily tokens (UTC days) Fri close -> Sat close, vs Fri settle -> Mon open (Sunday reopen)
g = yf.Ticker("GC=F").history(start="2019-09-01", interval="1d", auto_adjust=False)
g.index = pd.to_datetime(g.index.date); g = g[~g.index.duplicated(keep="last")]
tk = {}
for t in ("PAXG-USD", "XAUT-USD"):
    s = yf.Ticker(t).history(start="2019-09-01", interval="1d", auto_adjust=False)["Close"]
    s.index = pd.to_datetime(s.index.date); tk[t] = s
rows, days = [], list(g.index)
for i, d in enumerate(days[:-1]):
    m = days[i + 1]
    if d.weekday() != 4 or m.weekday() != 0 or (m - d).days != 3: continue
    sat = d + pd.Timedelta(days=1)
    mv = [float(s.loc[sat] / s.loc[d] - 1) for s in tk.values() if d in s.index and sat in s.index]
    if not mv: continue
    rows.append({"date": d, "tok": float(np.mean(mv)), "gap": float(g.loc[m, "Open"] / g.loc[d, "Close"] - 1)})
L = pd.DataFrame(rows).set_index("date")
ok = L["gap"].abs() >= bt.FLAT
n = int(ok.sum()); h = n // 2
x, y = L.loc[ok, "tok"], L.loc[ok, "gap"]
hit = (np.sign(x) == np.sign(y)).mean()
yrs = sorted(set(x.index.year))
print(f"\ndaily since {L.index[0].date()}: {n} weekends, token Fri->Sat move vs Sunday reopen: {hit*100:.1f}% ±{1.96*math.sqrt(.25/n)*100:.1f}, "
      f"corr {np.corrcoef(x, y)[0,1]:+.2f}, halves {(np.sign(x.iloc[:h]) == np.sign(y.iloc[:h])).mean()*100:.0f}% / {(np.sign(x.iloc[h:]) == np.sign(y.iloc[h:])).mean()*100:.0f}%")
print("  by year: " + "  ".join(f"{yr} {(np.sign(x[x.index.year == yr]) == np.sign(y[y.index.year == yr])).mean()*100:.0f}% ({int((x.index.year == yr).sum())})" for yr in yrs))
print(f"  always-bullish on the same weekends: {(y > 0).mean()*100:.1f}%")
