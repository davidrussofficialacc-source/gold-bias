"""Backtest the bias model on history, using the app's own vote code (engine.macro_votes).

    python backtest.py

Tests two things:
  A. Daily: votes from day t's close -> gold's move to day t+1's close (2010 onward).
     Weights are fitted on the early years only, then checked on the later years they never saw.
  B. New York session: votes from the previous close plus the overnight move -> gold from
     08:00 to 17:00 ET (last ~2 years of hourly data, the most Yahoo provides).
  C. Overnight: votes from day t's close -> gold from 18:00 to 08:00 ET (same 2 years).
B and C compare the original hand-set weights with the app's current weights (engine.PROFILES).

  D. The app's current NY / overnight / Asia / Sunday models, strong vs weak calls -> model_stats.json (shown in the app).
  E. Sunday reopen gap: ~15 years of weekends (daily proxy) plus the exact graded window (2 years hourly).
  F. Expected range per session (ranges.py): walk-forward coverage, written to model_stats.json.

Not testable here: the news vote (no free headline history) and the options pin (no options history).
Results are saved to data/backtest.json.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf

import data
import engine
import sessions
from data import ET

START = "2010-01-01"
SPLIT = "2021-01-01"          # fit weights before this date, test from it onward
FLAT = 0.001                  # moves under 0.10% are "flat" (same rule as live grading)
TICKERS = {"gold": "GC=F", "silver": "SI=F", "dxy": "DX-Y.NYB", "tnx": "^TNX",
           "vix": "^VIX", "tip": "TIP", "es": "ES=F"}
OUT = Path(__file__).parent / "data" / "backtest.json"


def load_daily() -> pd.DataFrame:
    cols = {}
    for k, t in TICKERS.items():
        h = yf.Ticker(t).history(start=START, interval="1d", auto_adjust=False)
        s = h["Close"].dropna()
        s.index = pd.to_datetime(s.index.date)
        cols[k] = s[~s.index.duplicated(keep="last")]
    df = pd.DataFrame(cols)
    df = df[df["gold"].notna()]
    real = data.real_yields(int(START[:4]))      # official US Treasury 10y real yield
    real.index = real.index.astype(df.index.dtype)
    df["real10"] = real.reindex(df.index)
    df = df.ffill()                              # align on gold's trading days; carry others forward
    return df.dropna()


def snaps_from_daily(df: pd.DataFrame) -> list[tuple[pd.Timestamp, dict]]:
    """For each day, the same 'snapshot' shape the live app builds, using data up to that close only."""
    out = []
    c = df
    sma20, sma50 = c["gold"].rolling(20).mean(), c["gold"].rolling(50).mean()
    for i in range(55, len(c)):
        row, prev, prev5 = c.iloc[i], c.iloc[i - 1], c.iloc[i - 5]
        snap = {}
        for k in TICKERS:
            snap[k] = {"last": float(row[k]), "prev_close": float(prev[k]),
                       "chg1": float(row[k] / prev[k] - 1), "chg5": float(row[k] / prev5[k] - 1)}
        snap["real10"] = {"last": float(row["real10"]), "prev_close": float(prev["real10"]),
                          "date": c.index[i].date().isoformat(), "fresh": True}
        snap["gold"]["sma20"] = float(sma20.iloc[i])
        snap["gold"]["sma50"] = float(sma50.iloc[i])
        out.append((c.index[i], snap))
    return out


def vote_matrix(snaps, extra=None) -> pd.DataFrame:
    rows, idx = [], []
    for d, snap in snaps:
        vs = engine.macro_votes(snap, {}) + [engine.gold_day_vote(snap)]
        if extra is not None and d in extra:
            vs = vs + [extra[d]]
        rows.append({v["key"]: v["value"] for v in vs})
        idx.append(d)
    return pd.DataFrame(rows, index=idx).fillna(0.0)


CURRENT = {"dxy": 2.0, "rates": 2.0, "real": 1.5, "vix": 1.0, "equities": 0.5, "trend": 1.5,
           "momentum": 1.0, "silver": 0.75, "overnight": 1.0}
NAMES = {"dxy": "US dollar (DXY)", "rates": "10-year yield", "real": "Real yields (Treasury)", "vix": "VIX",
         "equities": "Stocks (ES)", "trend": "Trend 20/50-day", "momentum": "Momentum 5-day",
         "silver": "Silver confirmation", "overnight": "Overnight move", "gold_day": "Gold's day move"}


def score(V: pd.DataFrame, w: dict) -> pd.Series:
    cols = [k for k in V.columns if k in w]
    tw = sum(abs(w[k]) for k in cols) or 1
    return sum(V[k] * w[k] for k in cols) / tw


def evaluate(s: pd.Series, ret: pd.Series, threshold=engine.LEAN_THRESHOLD) -> dict:
    s, ret = s.align(ret, join="inner")
    lean = np.where(s > threshold, 1, np.where(s < -threshold, -1, 0))
    directional = lean != 0
    moved = ret.abs() >= FLAT
    m = directional & moved
    wins = int(((np.sign(ret) == lean) & m).sum())
    losses = int(m.sum() - wins)
    up = ret[moved]
    bull_ret = ret[lean == 1].mean() if (lean == 1).any() else float("nan")
    bear_ret = ret[lean == -1].mean() if (lean == -1).any() else float("nan")
    # "Always bullish" on the same days the model made a directional call, for a fair comparison.
    base_wins = int(((ret > 0) & m).sum())
    return {
        "days": int(len(ret)),
        "calls": int(directional.sum()),
        "coverage": round(float(directional.mean()), 3),
        "hit_rate": round(wins / (wins + losses), 4) if wins + losses else None,
        "wins": wins, "losses": losses,
        "always_bullish_hit_rate": round(base_wins / m.sum(), 4) if m.sum() else None,
        "gold_up_days": round(float((up > 0).mean()), 4) if len(up) else None,
        "avg_ret_after_bullish_pct": round(float(bull_ret) * 100, 4),
        "avg_ret_after_bearish_pct": round(float(bear_ret) * 100, 4),
        # Daily P&L of following the lean (no costs): mean and annualised Sharpe.
        "strategy_avg_daily_pct": round(float((lean * ret).mean()) * 100, 4),
        "strategy_sharpe": round(float((lean * ret).mean() / ((lean * ret).std() or 1) * math.sqrt(252)), 2),
        # 95% interval for the hit rate, to show how much is noise.
        "hit_rate_ci95": round(1.96 * math.sqrt(0.25 / (wins + losses)), 4) if wins + losses else None,
    }


def factor_stats(V: pd.DataFrame, ret: pd.Series) -> dict:
    V, ret = V.align(ret, join="inner", axis=0)
    out = {}
    for k in V.columns:
        v = V[k]
        active = (v.abs() >= 0.2) & (ret.abs() >= FLAT)
        hits = (np.sign(v[active]) == np.sign(ret[active])).mean() if active.any() else float("nan")
        ic = float(np.corrcoef(v, ret)[0, 1]) if v.std() > 0 else 0.0
        out[k] = {"ic": round(ic, 4), "t": round(ic * math.sqrt(len(v)), 2),
                  "hit_rate_when_active": round(float(hits), 4), "active_days": int(active.sum())}
    return out


def fit_weights(V: pd.DataFrame, ret: pd.Series) -> dict:
    """Ridge regression of next-day return on the votes; keep only factors with a positive,
    reasonably significant effect; scale to the same total weight as today's model."""
    V, ret = V.align(ret, join="inner", axis=0)
    X = V.values
    y = ret.values / ret.std()
    lam = len(y) * 0.05
    beta = np.linalg.solve(X.T @ X + lam * np.eye(X.shape[1]), X.T @ y)
    stats = factor_stats(V, ret)
    raw = {}
    for k, b in zip(V.columns, beta):
        raw[k] = max(0.0, float(b)) if stats[k]["t"] > 1.5 else 0.0
    total = sum(raw.values())
    target = sum(CURRENT.get(k, 0) for k in V.columns)
    return {k: round(v / total * target, 2) if total else 0.0 for k, v in raw.items()}


# ---------------------------------------------------------------- B: New York session from hourly data

def known_close(daily_days, kind: str, day) -> pd.Timestamp | None:
    """The last daily close the app would know when this call is due (sessions.last_close_day): for the
    07:35 NY call the previous trading day, for the 17:30 calls the same day (Friday for Sunday evening)."""
    cutoff = pd.Timestamp(sessions.last_close_day(kind, pd.Timestamp(day).date()))
    known = [x for x in daily_days if x <= cutoff]
    return known[-1] if known else None


def overnight_move(h: pd.DataFrame, prev_day: pd.Timestamp, session_start) -> float | None:
    """The NY model's 'overnight move' input: gold from 18:00 ET of the previous trading evening up to,
    but not including, the bar at the NY session start (the live app reads it at ~07:45)."""
    on_start = pd.Timestamp(prev_day.date(), tz=ET) + pd.Timedelta(hours=18)
    on = h[(h.index >= on_start) & (h.index < session_start)]
    return float(on["Close"].iloc[-1]) / float(on["Open"].iloc[0]) - 1 if len(on) else None


def ny_session_dataset(daily: pd.DataFrame):
    h = yf.Ticker("GC=F").history(period="730d", interval="1h", auto_adjust=False)
    h = h.dropna(subset=["Close"])
    h.index = h.index.tz_convert(ET)
    snaps_by_day = dict(snaps_from_daily(daily))
    days = sorted(set(h.index.date))
    rets, extra, snaps = {}, {}, []
    daily_days = list(daily.index)
    for d in days:
        sess = sessions.hourly_slice(h, "ny", d)                 # 08:00-17:00 ET, as graded live
        if sess is None:
            continue
        ref, fin = float(sess["Open"].iloc[0]), float(sess["Close"].iloc[-1])
        pd_ = known_close(daily_days, "ny", d)                   # information available before the open
        if pd_ is None or pd_ not in snaps_by_day:
            continue
        key = pd.Timestamp(d)
        m = overnight_move(h, pd_, sess.index[0])
        if m is not None:
            extra[key] = engine.vote("overnight", "Overnight move", m / 0.006, 1.0, "", "price")
        snaps.append((key, snaps_by_day[pd_]))
        rets[key] = fin / ref - 1
    return snaps, extra, pd.Series(rets)


def overnight_dataset(daily: pd.DataFrame, hours: int | None = None, min_bars: int | None = None,
                      kind: str | None = None):
    """Votes from the last daily close before the call -> gold over the session (sessions.py windows).
    kind 'overnight' = 18:00 -> 08:00, 'asia' = 18:00 -> 02:00. (`hours=8` still means Asia, for the
    scripts in research/.) Sessions start Sunday-Thursday evenings, as live; Sunday evening uses Friday's
    close. Until 2026-11-29 Sunday evenings were left out here although the app calls them live."""
    kind = kind or ("asia" if hours == 8 else "overnight")
    h = yf.Ticker("GC=F").history(period="730d", interval="1h", auto_adjust=False).dropna(subset=["Close"])
    h.index = h.index.tz_convert(ET)
    snap_map = dict(snaps_from_daily(daily))
    snap_days = sorted(snap_map)
    rets, sn = {}, []
    for day in pd.date_range(h.index[0].tz_localize(None).normalize(), h.index[-1].tz_localize(None).normalize()):
        seg = sessions.hourly_slice(h, kind, day.date())
        if seg is None:
            continue
        known = known_close(snap_days, kind, day)
        if known is None:
            continue
        rets[day] = float(seg["Close"].iloc[-1]) / float(seg["Open"].iloc[0]) - 1
        sn.append((day, snap_map[known]))
    return sn, pd.Series(rets)


# ---------------------------------------------------------------- D: the app's current models, honestly

STATS_OUT = Path(__file__).parent / "model_stats.json"


def wilson(k: int, n: int, z: float = 1.96) -> list | None:
    """Wilson 95% interval for k hits out of n (assumes independent sessions)."""
    if not n:
        return None
    p = k / n
    c = (p + z * z / (2 * n)) / (1 + z * z / n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return [round(c - h, 4), round(c + h, 4)]


def block_ci(hits: np.ndarray, block: int = 10, reps: int = 2000, seed: int = 0) -> list | None:
    """Moving-block bootstrap 95% interval for a hit rate. Resampling runs of `block` consecutive calls
    keeps streaks (similar market regimes) together, so it shows how much wider the uncertainty is when
    sessions aren't independent. Fixed seed, so the published numbers are reproducible."""
    n = len(hits)
    if n < 2 * block:
        return None
    rng = np.random.default_rng(seed)
    k = int(math.ceil(n / block))
    ext = np.concatenate([hits, hits[:block]])                 # circular, so every call can start a block
    starts = rng.integers(0, n, size=(reps, k))
    idx = (starts[:, :, None] + np.arange(block)).reshape(reps, -1)[:, :n]
    means = ext[idx].mean(axis=1)
    return [round(float(np.percentile(means, 2.5)), 4), round(float(np.percentile(means, 97.5)), 4)]


def bucket(s: pd.Series, r: pd.Series, lo: float, hi: float) -> dict:
    s, r = s.align(r, join="inner")
    # same rule as engine.rate(): a directional call (|s| > LEAN_THRESHOLD) with lo <= |s| < hi
    m = (r.abs() >= FLAT) & (s.abs() > engine.LEAN_THRESHOLD) & (s.abs() >= lo) & (s.abs() < hi)
    n = int(m.sum())
    k = int((np.sign(s[m]) == np.sign(r[m])).sum()) if n else 0
    return {"hit": round(k / n, 4) if n else None, "n": n,
            "ci95": round(1.96 * math.sqrt(0.25 / n), 4) if n else None, "wilson": wilson(k, n)}


def honest(s: pd.Series, r: pd.Series) -> dict:
    """The comparisons a fair reader needs, all on the SAME sessions the model made a directional call:
    always bullish, always bearish, and 'same direction as the previous session of this kind'. Plus how
    often the model calls at all (coverage), how many calls ended flat, and a block-bootstrap interval."""
    s, r = s.align(r, join="inner")
    prev = r.shift(1)
    directional = s.abs() > engine.LEAN_THRESHOLD
    mv = r.abs() >= FLAT
    m = directional & mv
    n = int(m.sum())
    if not n:
        return {"n": 0}
    hits = (np.sign(s[m]) == np.sign(r[m])).to_numpy(dtype=float)
    pm = m & prev.notna() & (prev.abs() > 0)
    ab = float((r[m] > 0).mean())
    return {
        "sessions": int(len(r)), "directional_calls": int(directional.sum()),
        "coverage": round(float(directional.mean()), 4),
        "flat_share_of_calls": round(float((directional & ~mv).sum() / max(1, directional.sum())), 4),
        "bullish_share_of_calls": round(float((s[m] > 0).mean()), 4),
        "always_bullish_same": round(ab, 4), "always_bearish_same": round(1 - ab, 4),
        "previous_session_same": round(float((np.sign(prev[pm]) == np.sign(r[pm])).mean()), 4) if pm.any() else None,
        "block_ci95": block_ci(hits),
    }


# ---------------------------------------------------------------- E: Sunday reopen gap

SUNDAY_KEYS = ("trend", "momentum", "friday", "btc", "tokens")


def _hourly_et(ticker: str) -> pd.DataFrame:
    h = yf.Ticker(ticker).history(period="730d", interval="1h", auto_adjust=False).dropna(subset=["Close"])
    h.index = h.index.tz_convert(ET)
    return h


def _last_before(h: pd.DataFrame, ts) -> float | None:
    x = h[h.index < ts]
    return float(x["Close"].iloc[-1]) if len(x) and ts - x.index[-1] < pd.Timedelta(hours=3) else None


def sunday_datasets(daily: pd.DataFrame):
    """Weekend votes as of Friday's close -> two targets:
      long:  Friday's daily close -> Monday's daily open (the Sunday 18:00 ET reopen), 2010 onward.
             A proxy: Yahoo's Friday 'close' is the 13:30 ET settlement, not the 17:00 last trade.
      exact: last price before Fri 17:00 ET -> last price before Sun 19:00 ET, the window the app grades
             (hourly data, ~2 years)."""
    snaps = dict(snaps_from_daily(daily))
    g = yf.Ticker("GC=F").history(start=START, interval="1d", auto_adjust=False)
    g.index = pd.to_datetime(g.index.date)
    g = g[~g.index.duplicated(keep="last")]
    btc = yf.Ticker("BTC-USD").history(start="2014-01-01", interval="1d", auto_adjust=False)["Close"]
    btc.index = pd.to_datetime(btc.index.date)
    tokd = []
    for t in engine.TOKENS:
        s = yf.Ticker(t).history(start="2019-09-01", interval="1d", auto_adjust=False)["Close"]
        s.index = pd.to_datetime(s.index.date)
        tokd.append(s)
    rows, days = [], list(g.index)
    for i, d in enumerate(days[:-1]):
        m = days[i + 1]
        if d.weekday() != 4 or m.weekday() != 0 or (m - d).days != 3 or d not in snaps:
            continue                                   # Fridays followed by a normal Monday only
        s, sat = snaps[d], d + pd.Timedelta(days=1)
        b = float(btc.loc[sat] / btc.loc[d] - 1) if (d in btc.index and sat in btc.index) else None
        vs = {v["key"]: v["value"] for v in engine.macro_votes(s, {}) if v["key"] in ("trend", "momentum")}
        # daily token proxy: Friday -> Saturday (UTC days), so nothing after the Sunday reopen leaks in
        tm = [float(t.loc[sat] / t.loc[d] - 1) for t in tokd if d in t.index and sat in t.index]
        rows.append({"date": d, "gap": float(g.loc[m, "Open"]) / float(g.loc[d, "Close"]) - 1, **vs,
                     "friday": engine.clamp(s["gold"]["chg1"] / 0.012),
                     "btc": engine.clamp(b / 0.04) if b is not None else 0.0,
                     "tokens": engine.clamp(float(np.mean(tm)) / 0.004) if tm else np.nan})
    L = pd.DataFrame(rows).set_index("date")
    # exact window, with the token move measured the way the app does: Fri 17:00 -> Sun 17:15 ET
    h = _hourly_et("GC=F")
    toks = [_hourly_et(t) for t in engine.TOKENS]
    exact, X = {}, []
    for d in L.index:
        fri = pd.Timestamp(d.date(), tz=ET)
        f17, sun = fri + pd.Timedelta(hours=17), fri + pd.Timedelta(days=2)
        g0 = _last_before(h, f17)
        z = h[(h.index >= sun + pd.Timedelta(hours=18)) & (h.index < sun + pd.Timedelta(hours=19))]
        if g0 is None or not len(z):
            continue
        exact[d] = float(z["Close"].iloc[-1]) / g0 - 1
        mv = []
        for th in toks:
            a, b2 = _last_before(th, f17), _last_before(th, sun + pd.Timedelta(hours=17, minutes=15))
            if a and b2:
                mv.append(b2 / a - 1)
        X.append(dict(L.loc[d].drop("gap"), date=d, tokens=engine.clamp(float(np.mean(mv)) / 0.004) if mv else np.nan))
    X = pd.DataFrame(X).set_index("date")
    return L, pd.Series(exact, dtype=float), X


def sunday_section(daily: pd.DataFrame) -> dict:
    L, E, X = sunday_datasets(daily)
    w = {k: v for k, v in engine.PROFILES["sunday"].items() if k in SUNDAY_KEYS and v}
    print(f"\nE. SUNDAY GAP  long proxy {L.index[0].date()} → {L.index[-1].date()} ({len(L)} weekends), "
          f"exact window {E.index[0].date()} → {E.index[-1].date()} ({len(E)} weekends)")
    LT = L[L["tokens"].notna()]
    XT = X[X["tokens"].notna()]
    for title, V, r in (("long proxy (Fri close → Sun reopen)", L.fillna({"tokens": 0.0}), L["gap"]),
                        ("long proxy, weekends with token data", LT, LT["gap"]),
                        ("exact (Fri 17:00 → Sun 19:00)", XT, E.loc[XT.index])):
        fs = factor_stats(V[list(SUNDAY_KEYS)], r)
        print(f"  {title} ({len(r)}): " + "  ".join(f"{k} IC {fs[k]['ic']:+.3f} (t {fs[k]['t']:+.1f})" for k in SUNDAY_KEYS))
    V = XT
    E = E.loc[XT.index]
    s, a, big = score(V, w), E.abs(), V["friday"].abs() >= 0.5      # |Friday move| >= 0.6%
    sl = score(LT, w)
    L = LT
    gap = {"quiet_friday_pct": round(float(a[~big].median()) * 100, 3), "big_friday_pct": round(float(a[big].median()) * 100, 3),
           "n": int(len(a)), "big_friday_threshold_pct": 0.6}
    print(f"  gap size (median |move|): after a quiet Friday {gap['quiet_friday_pct']:.2f}%, after a big Friday "
          f"{gap['big_friday_pct']:.2f}%")
    return {"V": V, "r": E, "s": s, "gap_size": gap,
            "proxy_long": {"weekends": int(len(L)), "from": str(L.index[0].date()), "all": bucket(sl, L["gap"], 0, 9),
                           "always_bullish": round(float(((L["gap"] > 0) & (L["gap"].abs() >= FLAT)).sum()
                                                         / (L["gap"].abs() >= FLAT).sum()), 4)}}


def ranges_section() -> dict:
    """F. Expected range per session (ranges.py): walk-forward coverage over ~2 years of hourly gold, each
    session judged with k fitted only on the 60 sessions before it. Target: 70% close inside."""
    import ranges
    h = _hourly_et("GC=F")
    g = yf.Ticker("^GVZ").history(start=str((h.index[0] - pd.Timedelta(days=10)).date()), interval="1d")["Close"].dropna()
    g.index = pd.to_datetime(g.index.date)
    out = {}
    print(f"\nF. EXPECTED RANGE (target {ranges.TARGET:.0%} of sessions close inside, k from the last {ranges.WINDOW})")
    for kind in ranges.HOURS:
        z = ranges.session_moves(h, g, kind)["z"]
        wf = ranges.walk_forward(z)
        out[kind] = {**wf, "k_now": round(ranges.fit_k(z), 3), "target": ranges.TARGET, "window": ranges.WINDOW}
        print(f"  {kind:<10} coverage {pct(wf['coverage'])} over {wf['n']} sessions "
              f"(halves {pct(wf['halves'][0])} / {pct(wf['halves'][1])}), k now {out[kind]['k_now']:.2f}")
    return out


def model_stats(V2, r2, V3, r3, sunday=None, asia=None, ranges=None):
    """Score the app's current NY and overnight weights (engine.PROFILES) on each half of the hourly data
    and overall, split into strong (|score| >= engine.STRONG) and weak calls. Writes model_stats.json,
    which the app shows next to every call. Untestable votes (news, live session move) are left out."""
    V3 = V3.assign(drift=1.0)
    out = {"tested_from": str(r2.index[0].date()),
           "tested_to": str(min(r2.index[-1], pd.Timestamp(engine.MODEL_FROZEN_ON)).date()),
           "method": "Fixed weights scored on each half of ~2 years of hourly gold separately; the model was "
                     "chosen because it beat 'always bullish' in both halves. News is not included (no history).",
           "selection": {
               "in_sample": True, "model_version": engine.MODEL_VERSION, "frozen_on": engine.MODEL_FROZEN_ON,
               "candidates_tested": "about 40 models and single-factor screens across NY, overnight, Asia, Sunday "
                                    "and London (research/CANDIDATES.md)",
               "note": "These rates come from the same data the models were chosen on, so they are likely "
                       "optimistic. Only sessions after the freeze (post_freeze) and the live record are "
                       "out-of-sample."},
           "strong_threshold": engine.STRONG, "models": {}}
    if ranges:
        out["ranges"] = ranges
    print("\nD. THE APP'S CURRENT MODELS (engine.PROFILES)")
    runs = ([("ny", V2, r2), ("overnight", V3, r3)] + ([("asia",) + asia] if asia else [])
            + ([("sunday", sunday["V"], sunday["r"])] if sunday else []))
    frozen = pd.Timestamp(engine.MODEL_FROZEN_ON)
    for kind, V, r in runs:
        w = {k: v for k, v in engine.PROFILES[kind].items() if v and k in V.columns}
        s = score(V, w)
        s, r = s.align(r, join="inner")
        dev = r.index <= frozen                 # sessions the model was chosen on (in-sample)
        sd, rd = s[dev], r[dev]
        h = len(rd) // 2
        hd = honest(sd, rd)
        # "always bullish" is measured on the same sessions the model called (it used to be all sessions;
        # the difference was at most ~1 point, AUDIT_REPORT M3). The all-sessions figure is kept beside it.
        same_half = [honest(sd.iloc[:h], rd.iloc[:h]), honest(sd.iloc[h:], rd.iloc[h:])]
        mvd = rd.abs() >= FLAT
        res = {"weights": w, "sessions": int(len(rd)), "in_sample": True,
               "always_bullish": hd.get("always_bullish_same"),
               "always_bullish_all_sessions": round(float(((rd > 0) & mvd).sum() / mvd.sum()), 4),
               "all": bucket(sd, rd, 0, 9), "strong": bucket(sd, rd, engine.STRONG, 9), "weak": bucket(sd, rd, 0, engine.STRONG),
               "halves": [bucket(sd.iloc[:h], rd.iloc[:h], 0, 9), bucket(sd.iloc[h:], rd.iloc[h:], 0, 9)],
               "halves_always_bullish": [x.get("always_bullish_same") for x in same_half],
               "honest": hd,
               # Sessions after the freeze were never used to choose anything: a genuine out-of-sample replay
               # that grows every month (the live record is the other clean test).
               "post_freeze": dict(bucket(s[~dev], r[~dev], 0, 9), **{
                   "always_bullish_same": honest(s[~dev], r[~dev]).get("always_bullish_same"),
                   "from": str((frozen + pd.Timedelta(days=1)).date())})}
        if kind in ("overnight", "asia"):
            # Sunday-evening sessions follow the weekend gap and use Friday's data. They were left out of the
            # backtest until 2026-11-29 although the app calls them live, so they get their own numbers.
            sun = rd.index.weekday == 6
            res["by_evening"] = {
                "sunday": dict(bucket(sd[sun], rd[sun], 0, 9), always_bullish_same=honest(sd[sun], rd[sun]).get("always_bullish_same")),
                "weekday": dict(bucket(sd[~sun], rd[~sun], 0, 9), always_bullish_same=honest(sd[~sun], rd[~sun]).get("always_bullish_same"))}
            print(f"             by evening: Sunday {pct(res['by_evening']['sunday']['hit'])} (n={res['by_evening']['sunday']['n']}, "
                  f"always bullish {pct(res['by_evening']['sunday']['always_bullish_same'])}), Mon-Thu "
                  f"{pct(res['by_evening']['weekday']['hit'])} (n={res['by_evening']['weekday']['n']})")
        if kind == "sunday":
            res.update(gap_size=sunday["gap_size"], proxy_long=sunday["proxy_long"],
                       note="Made at 17:15 ET from the weekend move of gold-backed tokens (PAXG, XAUT), which trade "
                            "while futures are shut. Very small sample (see n); the 10:00 preview is less "
                            "reliable because less of the weekend is priced in.")
        out["models"][kind] = res
        hn, a = res["honest"], res["all"]
        print(f"             Wilson {pct(a['wilson'][0])}–{pct(a['wilson'][1])}, block bootstrap "
              f"{pct((hn.get('block_ci95') or [None])[0])}–{pct((hn.get('block_ci95') or [None, None])[1])} | "
              f"same sessions: bullish {pct(hn.get('always_bullish_same'))}, bearish {pct(hn.get('always_bearish_same'))}, "
              f"previous session {pct(hn.get('previous_session_same'))} | calls on {pct(hn.get('coverage'))} of sessions, "
              f"{pct(hn.get('flat_share_of_calls'))} ended flat | post-freeze n={res['post_freeze']['n']}")
        print(f"  {kind:<10} all {pct(res['all']['hit'])} (n={res['all']['n']})  strong {pct(res['strong']['hit'])} "
              f"(n={res['strong']['n']})  weak {pct(res['weak']['hit'])} (n={res['weak']['n']})  "
              f"halves {pct(res['halves'][0]['hit'])} / {pct(res['halves'][1]['hit'])}  "
              f"always-bullish {pct(res['always_bullish'])} ({pct(res['halves_always_bullish'][0])} / {pct(res['halves_always_bullish'][1])})")
    # Re-test rule (run monthly by .github/workflows/retest.yml): warn if a model no longer beats "always
    # bullish" overall, or falls more than 3 points behind it in either half. The app turns these into alerts.
    out["retested_at"] = pd.Timestamp.now(tz=ET).isoformat(timespec="minutes")
    out["warnings"] = []
    for kind, m in out["models"].items():
        if m["all"]["hit"] is None:
            continue
        if m["always_bullish"] is not None and m["all"]["hit"] <= m["always_bullish"]:
            out["warnings"].append({"kind": kind, "text": f"Overall {m['all']['hit'] * 100:.0f}% no longer beats "
                                                          f"'always bullish' ({m['always_bullish'] * 100:.0f}%)."})
        for i, (h, ab) in enumerate(zip(m["halves"], m["halves_always_bullish"])):
            if h["hit"] is not None and ab is not None and h["hit"] < ab - 0.03:
                out["warnings"].append({"kind": kind, "text": f"In the {'earlier' if i == 0 else 'recent'} half it got "
                                                              f"{h['hit'] * 100:.0f}% vs {ab * 100:.0f}% for 'always bullish'."})
    for w in out["warnings"]:
        print(f"  WARNING {w['kind']}: {w['text']}")
    STATS_OUT.write_text(json.dumps(out, indent=1))
    print(f"  saved {STATS_OUT.name}")


def pct(x):
    return "—" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x * 100:.1f}%"


def show(title: str, r: dict):
    print(f"  {title:<34} hit {pct(r['hit_rate'])} ±{pct(r['hit_rate_ci95'])}  "
          f"(always-bullish {pct(r['always_bullish_hit_rate'])})  calls {r['calls']}/{r['days']}  "
          f"bull→{r['avg_ret_after_bullish_pct']:+.3f}%  bear→{r['avg_ret_after_bearish_pct']:+.3f}%  "
          f"sharpe {r['strategy_sharpe']}")


def main():
    print("Downloading daily history...")
    daily = load_daily()
    snaps = snaps_from_daily(daily)
    V = vote_matrix(snaps)
    nxt = daily["gold"].shift(-1) / daily["gold"] - 1
    ret = nxt.reindex(V.index).dropna()
    V = V.loc[ret.index]
    train, test = V.index < pd.Timestamp(SPLIT), V.index >= pd.Timestamp(SPLIT)

    print(f"\nA. DAILY  {V.index[0].date()} → {V.index[-1].date()}  ({len(V)} days; fit on < {SPLIT}, test on ≥ {SPLIT})")
    fs_all = factor_stats(V, ret)
    fs_train, fs_test = factor_stats(V[train], ret[train]), factor_stats(V[test], ret[test])
    print(f"\n  {'factor':<22}{'IC train':>9}{'t':>7}{'IC test':>9}{'t':>7}{'hit test':>10}")
    for k in V.columns:
        print(f"  {NAMES.get(k, k):<22}{fs_train[k]['ic']:>9.3f}{fs_train[k]['t']:>7.1f}"
              f"{fs_test[k]['ic']:>9.3f}{fs_test[k]['t']:>7.1f}{pct(fs_test[k]['hit_rate_when_active']):>10}")

    cur_w = {k: CURRENT.get(k, 0) for k in V.columns}
    fit_w = fit_weights(V[train], ret[train])
    eq_w = {k: 1.0 for k in V.columns}
    res = {}
    print()
    for name, w in (("current weights", cur_w), ("fitted weights", fit_w), ("equal weights", eq_w)):
        for part, mask in (("train", train), ("test", test)):
            r = evaluate(score(V[mask], w), ret[mask])
            res[f"daily_{name}_{part}"] = r
            show(f"{name} [{part}]", r)
    print(f"\n  fitted weights (from {START[:4]}–{int(SPLIT[:4]) - 1} only): {fit_w}")

    # by year, current vs fitted, test period
    print("\n  by year (hit rate)       current   fitted   gold up-days")
    sc_cur, sc_fit = score(V, cur_w), score(V, fit_w)
    for y in sorted(set(V.index.year)):
        m = V.index.year == y
        a, b = evaluate(sc_cur[m], ret[m]), evaluate(sc_fit[m], ret[m])
        print(f"  {y}{'' if y >= int(SPLIT[:4]) else ' (train)':<20} {pct(a['hit_rate']):>8} {pct(b['hit_rate']):>8} {pct(a['gold_up_days']):>10}")

    print("\nDownloading 2 years of hourly gold for the New York session test...")
    s2, extra, r2 = ny_session_dataset(daily)
    V2 = vote_matrix(s2, extra).loc[r2.index]
    fs2 = factor_stats(V2, r2)
    print(f"\nB. NEW YORK SESSION 08:00→17:00 ET  {r2.index[0].date()} → {r2.index[-1].date()}  ({len(r2)} sessions)")
    print(f"\n  {'factor':<22}{'IC':>8}{'t':>7}{'hit when active':>17}")
    for k in V2.columns:
        print(f"  {NAMES.get(k, k):<22}{fs2[k]['ic']:>8.3f}{fs2[k]['t']:>7.1f}{pct(fs2[k]['hit_rate_when_active']):>17}")
    half = len(r2) // 2
    print()
    for name, w in (("original weights", CURRENT), ("app weights (engine.PROFILES['ny'])", engine.PROFILES["ny"])):
        for part, sl in (("1st half", slice(0, half)), ("2nd half", slice(half, None)), ("all", slice(None))):
            r = evaluate(score(V2.iloc[sl], w), r2.iloc[sl])
            res[f"ny_{name}_{part}"] = r
            show(f"{name[:16]} {part}", r)

    s3, r3 = overnight_dataset(daily)
    V3 = vote_matrix(s3).loc[r3.index]
    fs3 = factor_stats(V3, r3)
    print(f"\nC. OVERNIGHT 18:00→08:00 ET  {r3.index[0].date()} → {r3.index[-1].date()}  ({len(r3)} sessions)")
    print(f"\n  {'factor':<22}{'IC':>8}{'t':>7}{'hit when active':>17}")
    for k in V3.columns:
        print(f"  {NAMES.get(k, k):<22}{fs3[k]['ic']:>8.3f}{fs3[k]['t']:>7.1f}{pct(fs3[k]['hit_rate_when_active']):>17}")
    print()
    half = len(r3) // 2
    for name, w in (("original weights", CURRENT), ("app weights (engine.PROFILES['overnight'])", engine.PROFILES["overnight"])):
        for part, sl in (("1st half", slice(0, half)), ("2nd half", slice(half, None)), ("all", slice(None))):
            r = evaluate(score(V3.iloc[sl], w), r3.iloc[sl])
            res[f"overnight_{name}_{part}"] = r
            show(f"{name[:16]} {part}", r)
    m = r3.abs() >= FLAT
    print(f"  always bullish overnight: hit {pct(((r3 > 0) & m).sum() / m.sum())}, avg {r3.mean() * 100:+.3f}% per session")
    fs2 = {"ny": fs2, "overnight": fs3}

    s4, r4 = overnight_dataset(daily, kind="asia")                   # Asia: 18:00 -> 02:00 ET
    V4 = vote_matrix(s4).loc[r4.index]
    model_stats(V2, r2, V3, r3, sunday_section(daily), (V4, r4), ranges_section())

    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({"results": res, "fitted_weights": fit_w, "current_weights": CURRENT,
                               "factors_daily_all": fs_all, "factors_daily_train": fs_train,
                               "factors_daily_test": fs_test, "factors_sessions": fs2,
                               "app_profiles": engine.PROFILES,
                               "split": SPLIT, "start": START}, indent=1))
    print(f"\nSaved {OUT}")


if __name__ == "__main__":
    main()
