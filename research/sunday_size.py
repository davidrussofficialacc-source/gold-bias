import numpy as np, pandas as pd, sys
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.dirname(__import__("os").path.abspath(__file__))))
import backtest as bt
L = pd.read_pickle(r"D:\tools\tmp\sunday_long.pkl"); E = pd.read_pickle(r"D:\tools\tmp\sunday_exact.pkl")
V = L.loc[E.index]
s = bt.score(V, {"trend": 1.5, "momentum": 1.0, "friday": 1.0, "btc": 0.75})
a = E.abs()
print(f"exact window |move|: median {a.median()*100:.2f}%  mean {a.mean()*100:.2f}%  75th {a.quantile(.75)*100:.2f}%  90th {a.quantile(.9)*100:.2f}%")
print(f"corr(|score|, |move|) = {np.corrcoef(s.abs(), a)[0,1]:+.3f}   corr(|friday move|, |move|) = {np.corrcoef(V['friday'].abs(), a)[0,1]:+.3f}")
f = V["friday"].abs() >= .5
print(f"|move| median after big Friday (|chg|>=0.6%): {a[f].median()*100:.2f}% ({int(f.sum())})  vs quiet Friday {a[~f].median()*100:.2f}% ({int((~f).sum())})")
app = 0.0015 + 0.0025 * s.abs()
print(f"app's current estimate: median {app.median()*100:.2f}% (real median {a.median()*100:.2f}%)")
h = len(E) // 2
print(f"halves: median |move| {a.iloc[:h].median()*100:.2f}% / {a.iloc[h:].median()*100:.2f}%")
