"""Do big US data days (CPI, jobs report, FOMC decision) change how well the NY call works, or how big the move is?
Official dates: BLS archive pages (CPI, Employment Situation) and the Fed's FOMC calendar."""
import re, sys, math
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.dirname(__import__("os").path.abspath(__file__))))
import numpy as np, pandas as pd, requests, yfinance as yf
import backtest as B, engine, ranges
from data import ET

CPI = "2024-01-11,2024-02-13,2024-03-12,2024-04-10,2024-05-15,2024-06-12,2024-07-11,2024-08-14,2024-09-11,2024-10-10,2024-11-13,2024-12-11,2025-01-15,2025-02-12,2025-03-12,2025-04-10,2025-05-13,2025-06-11,2025-07-15,2025-08-12,2025-09-11,2025-10-24,2025-12-18,2026-01-13,2026-02-13,2026-03-11,2026-04-10,2026-05-12,2026-06-10,2026-07-14,2026-08-12,2026-09-11,2026-10-14,2026-11-10".split(",")
NFP = "2024-01-05,2024-02-02,2024-03-08,2024-04-05,2024-05-03,2024-06-07,2024-07-05,2024-08-02,2024-09-06,2024-10-04,2024-11-01,2024-12-06,2025-01-10,2025-02-07,2025-03-07,2025-04-04,2025-05-02,2025-06-06,2025-07-03,2025-08-01,2025-09-05,2025-11-20,2025-12-16,2026-01-09,2026-02-11,2026-03-06,2026-04-03,2026-05-08,2026-06-05,2026-07-02,2026-08-07,2026-09-04,2026-10-02,2026-11-06".split(",")

html = requests.get("https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
                    headers={"User-Agent": "Mozilla/5.0"}, timeout=30).text
MONTHS = {m: i for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July", "August",
                                       "September", "October", "November", "December"], 1)}
FOMC = []
for ym in re.finditer(r"(\d{4}) FOMC Meetings(.*?)(?=\d{4} FOMC Meetings|$)", html, re.S):
    year, block = int(ym.group(1)), ym.group(2)
    for m in re.finditer(r'fomc-meeting__month[^>]*>\s*<strong>([A-Za-z/]+)</strong>.*?fomc-meeting__date[^>]*>([^<]+)<', block, re.S):
        mon, days = m.group(1).split("/")[-1], re.sub(r"\*", "", m.group(2)).strip()
        last = re.findall(r"\d+", days)
        if mon in MONTHS and last and "(" not in days and "notation" not in days.lower():
            FOMC.append(f"{year}-{MONTHS[mon]:02d}-{int(last[-1]):02d}")
FOMC = sorted(set(d for d in FOMC if "2024-01-01" <= d <= "2026-11-28"))
print("FOMC decisions:", len(FOMC), FOMC[:3], "...", FOMC[-3:])

EV = {"CPI": set(CPI), "Jobs": set(NFP), "FOMC": set(FOMC)}
ANY = set().union(*EV.values())

daily = B.load_daily()
s2, extra, r2 = B.ny_session_dataset(daily)
V2 = B.vote_matrix(s2, extra).loc[r2.index]
w = {k: v for k, v in engine.PROFILES["ny"].items() if v and k in V2.columns}
s = B.score(V2, w)
days = pd.Series([d.date().isoformat() for d in r2.index], index=r2.index)

def hit(mask):
    b = B.bucket(s[mask], r2[mask], 0, 9)
    return b
print(f"\nNY sessions {r2.index[0].date()} -> {r2.index[-1].date()}: {len(r2)}")
print("NY model hit rate:")
for name, ds in [("all event days", ANY)] + list(EV.items()):
    m = days.isin(ds)
    b, o = hit(m), hit(~days.isin(ANY))
    print(f"  {name:<15} {b['hit']*100 if b['hit'] else float('nan'):5.1f}% (n={b['n']}, ±{(b['ci95'] or 0)*100:.0f})   other days {o['hit']*100:.1f}% (n={o['n']})")
print("  median |NY move|: event days %.2f%%, other days %.2f%%" % (r2[days.isin(ANY)].abs().median() * 100, r2[~days.isin(ANY)].abs().median() * 100))

# Range: walk-forward k (last 60 sessions), coverage on event vs other days
h = B._hourly_et("GC=F")
g = yf.Ticker("^GVZ").history(start="2024-01-01", interval="1d")["Close"].dropna()
g.index = pd.to_datetime(g.index.date)
z = ranges.session_moves(h, g, "ny")["z"]
ks = pd.Series([ranges.fit_k(z.iloc[:i]) for i in range(60, len(z))], index=z.index[60:])
zz = z.loc[ks.index]
inside = zz <= ks
zd = pd.Series([d.date().isoformat() for d in zz.index], index=zz.index)
print("\nNY expected range (target 70%):")
for name, ds in [("all event days", ANY)] + list(EV.items()):
    m = zd.isin(ds)
    print(f"  {name:<15} inside {inside[m].mean()*100:5.1f}% (n={m.sum()})")
oth = ~zd.isin(ANY)
print(f"  {'other days':<15} inside {inside[oth].mean()*100:5.1f}% (n={oth.sum()})")
# What widening on event days would restore ~70% there (fit on first half of event days, check second half)?
ev = zz[zd.isin(ANY)] / ks[zd.isin(ANY)]
hh = len(ev) // 2
f = float(ev.iloc[:hh].quantile(0.70))
print(f"  widen factor fitted on earlier event days: x{f:.2f}; later event days inside with it: {(ev.iloc[hh:] <= f).mean()*100:.1f}% "
      f"(n={len(ev) - hh}), without: {(ev.iloc[hh:] <= 1).mean()*100:.1f}%")
evo = zz[oth] / ks[oth]
print(f"  other days median z/k {evo.median():.2f}, event days {ev.median():.2f}")

fa = float(ev.quantile(0.70)); print(f'  factor on all event days: x{fa:.2f}; coverage x1.5: {(ev <= 1.5).mean()*100:.1f}%, x1.6: {(ev <= 1.6).mean()*100:.1f}%, x1.4: {(ev <= 1.4).mean()*100:.1f}%')
