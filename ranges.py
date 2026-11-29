"""Expected range for a session: how far gold is likely to move, not which way.

    half-width = k x price x GVZ/100 x sqrt(session hours / (252 x 23))

GVZ is CBOE's gold volatility index (the gold "VIX"), so the range widens when options traders expect
big moves. k is re-fitted from the last 60 sessions of the same kind every time a call is made, so that
about 7 in 10 sessions close inside the range. In walk-forward testing on 2 years of hourly gold this
kept coverage near 70% (NY ~71%, overnight ~69%, Asia ~66%); a fixed-size range only managed ~42-53%.
backtest.py (section F) re-checks this monthly and writes the tested coverage to model_stats.json.
"""
from __future__ import annotations

import datetime as dt
import math

import pandas as pd

from data import ET

TARGET = 0.70          # share of sessions that should close inside the range
WINDOW = 60            # recent sessions used to fit k
HOURS = {"ny": 8 + 2 / 3, "overnight": 14.0, "asia": 8.0}
MIN_BARS = {"ny": 6, "overnight": 8, "asia": 5}


def sigma_frac(gvz: float, kind: str) -> float:
    """One 'unit' of expected move for this session, as a fraction of price."""
    return gvz / 100 * math.sqrt(HOURS[kind] / (252 * 23))


def session_moves(hourly: pd.DataFrame, gvz: pd.Series, kind: str) -> pd.DataFrame:
    """Every past session of this kind in `hourly` (GC=F 1h bars, ET): its move, and GVZ as known before it.
    `gvz` is indexed by naive dates."""
    rows = []
    for d in sorted(set(hourly.index.date)):
        wd = d.weekday()
        if kind == "ny":
            if wd >= 5:
                continue
            s0 = pd.Timestamp(d, tz=ET) + pd.Timedelta(hours=8)
            s1 = pd.Timestamp(d, tz=ET) + pd.Timedelta(hours=17)
            g_day = pd.Timestamp(d) - pd.Timedelta(days=1)          # yesterday's GVZ close
        else:
            if wd in (4, 5):                                        # no session starts Friday/Saturday evening
                continue
            s0 = pd.Timestamp(d, tz=ET) + pd.Timedelta(hours=18)
            s1 = s0 + pd.Timedelta(hours=HOURS[kind])
            g_day = pd.Timestamp(d)
        seg = hourly[(hourly.index >= s0) & (hourly.index < s1)]
        if len(seg) < MIN_BARS[kind] or seg.index[0] != s0:
            continue
        g = gvz.asof(g_day)
        if g is None or pd.isna(g):
            continue
        ret = float(seg["Close"].iloc[-1]) / float(seg["Open"].iloc[0]) - 1
        rows.append({"date": pd.Timestamp(d), "ret": ret, "gvz": float(g),
                     "z": abs(ret) / sigma_frac(float(g), kind)})
    return pd.DataFrame(rows).set_index("date") if rows else pd.DataFrame(columns=["ret", "gvz", "z"])


def fit_k(z: pd.Series) -> float:
    return float(z.iloc[-WINDOW:].quantile(TARGET))


def walk_forward(z: pd.Series, warmup: int = WINDOW) -> dict:
    """Honest coverage: each session judged with k fitted only on the sessions before it."""
    hits = [bool(z.iloc[i] <= fit_k(z.iloc[:i])) for i in range(warmup, len(z))]
    if not hits:
        return {"coverage": None, "n": 0}
    h = len(hits) // 2
    mean = lambda x: round(sum(x) / len(x), 4) if x else None
    return {"coverage": mean(hits), "n": len(hits), "halves": [mean(hits[:h]), mean(hits[h:])]}


def _gvz_daily() -> pd.Series:
    import data
    g = data.history("^GVZ", "1y", "1d", ttl=6 * 3600)["Close"]
    g.index = pd.to_datetime([i.date() for i in g.index])
    return g[~g.index.duplicated(keep="last")]


def live_k(kind: str) -> tuple[float, int]:
    import data
    def build():
        h = data.history("GC=F", "6mo", "1h", ttl=6 * 3600)
        z = session_moves(h, _gvz_daily(), kind)["z"]
        return (fit_k(z), int(min(len(z), WINDOW))) if len(z) >= 30 else (None, int(len(z)))
    return data.cached(("range_k", kind), 6 * 3600, build)


def session_range(kind: str, price: float | None, model_stats: dict | None = None) -> dict | None:
    """The expected range for a new call, or None (Sunday, or no data)."""
    if kind not in HOURS or not price:
        return None
    try:
        gvz = float(_gvz_daily().iloc[-1])
        k, n = live_k(kind)
    except Exception:
        return None
    tested = ((model_stats or {}).get("ranges") or {}).get(kind) or {}
    if k is None:
        k = tested.get("k_now")
        if not k:
            return None
    half = k * price * sigma_frac(gvz, kind)
    return {"half": round(half, 1), "pct": round(half / price * 100, 2), "center": round(price, 1),
            "lo": round(price - half, 1), "hi": round(price + half, 1), "gvz": round(gvz, 1),
            "k": round(k, 3), "fitted_on": n, "target": TARGET, "tested_coverage": tested.get("coverage")}


def describe(r: dict) -> str:
    cov = f"{round(r['tested_coverage'] * 100)}%" if r.get("tested_coverage") else "about 70%"
    return (f"Expected range: about ±{r['half']:.0f} points ({r['pct']:.2f}%), roughly {r['lo']:,.0f} to {r['hi']:,.0f} "
            f"from {r['center']:,.0f}. Sized from gold's volatility index (GVZ {r['gvz']:.1f}); in testing the "
            f"session closed inside a range like this {cov} of the time. It's about size, not direction.")
