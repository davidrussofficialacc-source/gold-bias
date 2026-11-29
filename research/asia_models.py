import sys
import numpy as np, pandas as pd
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.dirname(__import__("os").path.abspath(__file__))))
import backtest as bt, engine
D = pd.read_pickle(r"D:\tools\tmp\ny_asia.pkl")
y = D["asia"]
def hit(s, lo=0.0):
    ok = s.notna() & y.notna() & (y.abs() >= bt.FLAT) & (s.abs() > engine.LEAN_THRESHOLD) & (s.abs() >= lo)
    a, b = s[ok], y[ok]; h = len(a) // 2
    f = lambda p, q: (np.sign(p) == np.sign(q)).mean() * 100
    return f"{f(a, b):5.1f}% n={len(a):<3} halves {f(a.iloc[:h], b.iloc[:h]):.0f}%/{f(a.iloc[h:], b.iloc[h:]):.0f}%"
yy = y[y.abs() >= bt.FLAT]; h = len(yy) // 2
print(f"Asia 18:00->02:00 ET, always-bullish {(yy > 0).mean()*100:.1f}% (halves {(yy.iloc[:h] > 0).mean()*100:.0f}%/{(yy.iloc[h:] > 0).mean()*100:.0f}%)")
models = {
    "A1 dollar/10y/real reversed": (-D.v_dxy - D.v_rates - D.v_real) / 3,
    "A2 A1 + VIX + stocks": (-D.v_dxy - D.v_rates - D.v_real + D.v_vix + D.v_equities) / 5,
    "A3 A1 + drift (= overnight model)": (-D.v_dxy - D.v_rates - D.v_real + 1) / 4,
}
for n, s in models.items():
    print(f"  {n:<36} all {hit(s)}   strong {hit(s, .5)}   weak {hit(s.where(s.abs() < .5))}")
