"""Turns market data into votes, a lean, and session windows."""
from __future__ import annotations

import datetime as dt

import sessions
from data import ET, move_since, now_et

LEAN_THRESHOLD = 0.12


def clamp(x: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def pct(x: float) -> str:
    return f"{x * 100:+.2f}%"


def vote(key, name, value, weight, reason, group="macro"):
    return {"key": key, "name": name, "value": round(clamp(value), 3), "weight": weight, "reason": reason, "group": group}


def lean_of(score: float) -> str:
    if score > LEAN_THRESHOLD:
        return "bullish"
    if score < -LEAN_THRESHOLD:
        return "bearish"
    return "neutral"


def combine(votes: list[dict]) -> dict:
    tw = sum(v["weight"] for v in votes) or 1
    score = sum(v["value"] * v["weight"] for v in votes) / tw
    return {"score": round(score, 3), "lean": lean_of(score), "confidence": round(min(1.0, abs(score) / 0.6), 2)}


# ---------------------------------------------------------------- factor votes

def macro_votes(snap: dict, levels: dict) -> list[dict]:
    v: list[dict] = []
    ok = lambda k: k in snap and "last" in snap[k]

    if ok("dxy"):
        c = snap["dxy"]["chg1"]
        v.append(vote("dxy", "US dollar (DXY)", -c / 0.005, 2.0,
                      f"DXY {pct(c)} at {snap['dxy']['last']:.2f}. A {'stronger' if c > 0 else 'weaker'} dollar "
                      f"{'weighs on' if c > 0 else 'supports'} gold."))
    if ok("tnx"):
        bp = (snap["tnx"]["last"] - snap["tnx"]["prev_close"]) * 100
        v.append(vote("rates", "10-year yield", -bp / 8, 2.0,
                      f"10y at {snap['tnx']['last']:.2f}% ({bp:+.1f} bp). Higher yields raise the cost of holding "
                      f"gold; lower yields help it."))
    if ok("real10") and snap["real10"].get("fresh"):
        r = snap["real10"]
        bp = (r["last"] - r["prev_close"]) * 100
        v.append(vote("real", "Real yields (10y TIPS, US Treasury)", -bp / 4, 1.5,
                      f"10-year real yield {r['last']:.2f}% ({bp:+.1f} bp on {r['date']}, official Treasury data). "
                      f"Falling real yields are gold's strongest driver; rising ones weigh on it."))
    elif ok("tip"):
        # Fallback when Treasury hasn't published today's figure yet: the TIP ETF as a same-day proxy.
        c5 = snap["tip"]["chg5"]
        v.append(vote("real", "Real yields (TIP ETF, 5 days)", c5 / 0.008, 1.5,
                      f"TIP {pct(c5)} over 5 days. TIP rising means real yields falling, which is gold's "
                      f"strongest long-run driver."))
    if ok("vix"):
        c, lvl = snap["vix"]["chg1"], snap["vix"]["last"]
        val = clamp(c / 0.15) * 0.7 + (0.3 if lvl > 25 else -0.2 if lvl < 15 else 0)
        v.append(vote("vix", "Fear gauge (VIX)", val, 1.0,
                      f"VIX {lvl:.1f} ({pct(c)}). Rising fear tends to bring safe-haven buying; calm markets "
                      f"take that support away."))
    if ok("es"):
        c = snap["es"]["chg1"]
        v.append(vote("equities", "Stocks (ES futures)", -c / 0.015, 0.5,
                      f"S&P futures {pct(c)}. A sharp equity selloff usually helps gold as a haven; a "
                      f"risk-on rally takes some of that bid away."))
    if ok("gold"):
        g = snap["gold"]
        s20, s50 = g["sma20"], g["sma50"]
        val = (0.5 if g["last"] > s20 else -0.5) + (0.5 if s20 > s50 else -0.5)
        v.append(vote("trend", "Trend (20/50-day averages)", val, 1.5,
                      f"Gold {g['last']:.1f} is {'above' if g['last'] > s20 else 'below'} its 20-day "
                      f"({s20:.1f}), and the 20-day is {'above' if s20 > s50 else 'below'} the 50-day ({s50:.1f}).",
                      "price"))
        v.append(vote("momentum", "Momentum (5 days)", g["chg5"] / 0.02, 1.0,
                      f"Gold {pct(g['chg5'])} over 5 sessions.", "price"))
        if ok("silver"):
            gs, ss = g["chg1"], snap["silver"]["chg1"]
            same = (gs > 0) == (ss > 0)
            val = (1 if gs > 0 else -1) * min(1, abs(ss) / 0.01) if same else 0
            v.append(vote("silver", "Silver confirmation", val, 0.75,
                          f"Silver {pct(ss)} vs gold {pct(gs)}: "
                          + ("moving together, which confirms the move." if same else "diverging, so no confirmation."),
                          "price"))
    if levels and not levels.get("error") and levels.get("max_pain") and levels.get("expected_move"):
        spot, mp, em = levels["gc_spot"], levels["max_pain"], levels["expected_move"]
        val = clamp((mp - spot) / em) * 0.8
        v.append(vote("pin", "Options pin (max pain)", val, 0.75,
                      f"Nearest-expiry max pain ≈ {mp:.0f} vs gold {spot:.0f} (expected move ±{em:.0f}). Price often "
                      f"drifts toward max pain into expiry. Gamma regime: {levels['regime']}.", "options"))
    return v


def news_vote(news_score: float | None, note: str) -> dict | None:
    if news_score is None:
        return None
    return vote("news", "News and headlines", news_score, 1.0, note, "news")


def gold_day_vote(snap: dict) -> dict | None:
    if "gold" not in snap or "last" not in snap["gold"]:
        return None
    c = snap["gold"]["chg1"]
    return vote("gold_day", "Gold's move today", c / 0.01, 1.0,
                f"Gold {pct(c)} on the day.", "price")


# ---------------------------------------------------------------- weights per call, from backtest.py
# Weight 0 drops a factor. A negative weight flips its vote: in the overnight session gold has
# tended to undo whatever the dollar and yields did during the day.
#
# Chosen 2026-11-29 by testing a few simple, pre-declared models on each half of 2 years of hourly
# data separately (backtest.py, section D). Kept only what beat "always bullish" in BOTH halves:
#   New York:  overnight move + trend (the overnight move was the one factor picked independently in
#              both halves). Dollar, yields, VIX, stocks, momentum and silver failed that test.
#   Overnight: dollar / 10y / real yields reversed, plus a bullish drift (gold rose on ~58% of nights);
#              the drift size was tuned on one half and held up on the other.
# News has no history to test, so it keeps a small hand-set weight. The options pin is untested
# and was dropped.
PROFILES = {
    "ny": {"overnight": 1.0, "trend": 1.0, "news": 0.5, "session": 1.0,
           "real": 0, "dxy": 0, "rates": 0, "vix": 0, "equities": 0, "momentum": 0, "silver": 0,
           "gold_day": 0, "pin": 0, "drift": 0},
    "overnight": {"dxy": -1.0, "rates": -1.0, "real": -1.0, "drift": 1.0, "news": 0.5, "session": 1.0,
                  "gold_day": 0, "vix": 0, "equities": 0, "trend": 0, "momentum": 0, "silver": 0, "pin": 0,
                  "overnight": 0},
    # Asia (18:00-02:00 ET): the overnight reversal mostly happens here. Dollar / 10y / real yields reversed,
    # plus VIX and stocks (a sell-off helps gold), each passed in both halves of 2 years of hourly data:
    # 61.5% overall, 70.9% on strong calls, vs 51% always-bullish. No drift: Asia alone has none.
    "asia": {"dxy": -1.0, "rates": -1.0, "real": -1.0, "vix": 1.0, "equities": 1.0, "news": 0.5, "session": 1.0,
             "drift": 0, "gold_day": 0, "trend": 0, "momentum": 0, "silver": 0, "pin": 0, "overnight": 0},
    # Sunday gap: trend, momentum, Friday's close, Bitcoin and Friday's NY call all tested near a coin flip
    # (~750 weekends daily, ~100 exact). The weekend move of gold-backed tokens (PAXG, XAUT) called the
    # reopen right ~70% of the time at 17:30 ET (both halves > 60%; ~65% on daily data since 2019), so the
    # final Sunday call is made at 17:15 ET from the tokens. Friday's move still sets the gap SIZE.
    "sunday": {"tokens": 2.0, "news": 0.5,
               "trend": 0, "momentum": 0, "friday": 0, "btc": 0, "fri_call": 0, "gold_day": 0, "drift": 0},
}
REVERSAL_NOTE = (" Backtest: overnight, gold has tended to reverse this daytime effect, "
                 "so this vote is flipped.")
STRONG = 0.5          # |score| at or above this is a "strong" call (tested separately from weak ones)


def drift_vote() -> dict:
    return vote("drift", "Overnight drift", 1.0, 1.0,
                "Over the last 2 years gold rose on about 58% of nights (Asia + London), so overnight calls "
                "start with a small bullish tilt. A strong reversal signal can still outweigh it.", "price")


# Tested accuracy of the current models, written by backtest.py (section D) to model_stats.json.
def _load_stats() -> dict:
    import json
    from pathlib import Path
    try:
        return json.loads((Path(__file__).parent / "model_stats.json").read_text())
    except Exception:
        return {}


MODEL_STATS = _load_stats()


def rate(combined: dict, kind: str, now: dt.datetime | None = None, day: dt.date | None = None) -> dict:
    """Attach how often calls like this one were right in the (in-sample) backtest. `confidence` becomes that
    historical hit rate. It is NOT a probability for this call (see RESEARCH_METHODOLOGY.md)
    (0.5 = untested), and `strength` keeps the raw 0-1 size of the score for the gauge.
    Overnight/Asia calls made for a Sunday evening use the Sunday-evening backtest numbers: those sessions
    did much worse than Monday-Thursday ones (no edge over always-bullish), so the overall rate would mislead.
    This changes only the reported record, never the call itself (the model stays frozen)."""
    prof = profile_for(kind, now)
    strong = abs(combined["score"]) >= STRONG
    m = MODEL_STATS.get("models", {}).get(prof or "") or {}
    st = m.get("strong" if strong else "weak")
    subset = None
    sun = (m.get("by_evening") or {}).get("sunday")
    if kind in ("overnight", "asia") and day is not None and day.weekday() == 6 and sun and sun.get("n"):
        st, subset = sun, "sunday_evening"
    out = dict(combined, strength=round(min(1.0, abs(combined["score"]) / 0.6), 2),
               grade="strong" if strong else "weak")
    if combined["lean"] != "neutral" and st and st.get("n"):
        out.update(confidence=round(st["hit"], 3),
                   tested={"hit": st["hit"], "n": st["n"], "model": prof, "subset": subset,
                           "always_bullish": st.get("always_bullish_same")})
    else:
        out.update(confidence=0.5, tested=None)
    return out


def profile_for(kind: str, now: dt.datetime | None = None) -> str | None:
    if kind in PROFILES:
        return kind
    if kind == "now":
        s = current_session(now)["name"]
        # At the weekend the next session is Sunday evening's Asia open, so read it with the overnight model.
        return "ny" if s == "New York" else "overnight" if s in ("Asia", "London", "Daily break", "Weekend") else None
    return None


def apply_profile(votes: list[dict], kind: str, now: dt.datetime | None = None) -> list[dict]:
    """Re-weight (and drop or flip) votes using the backtested weights for this call."""
    prof = PROFILES.get(profile_for(kind, now) or "")
    if not prof:
        return [v for v in votes if v["key"] != "gold_day"]
    out = []
    for v in votes:
        w = prof.get(v["key"], v["weight"])
        if w == 0:
            continue
        v = dict(v, weight=abs(w))
        if w < 0:
            v["value"] = -v["value"]
            v["reason"] += REVERSAL_NOTE
        out.append(v)
    return out


# ---------------------------------------------------------------- model version (frozen)
# The models above are FROZEN as v1 on 2026-11-29: every accuracy number shown so far comes from the same
# ~2 years of data the models were chosen on (in-sample, selection-biased; see AUDIT_REPORT.md M1). From
# now on the live record is the real test, so the weights must not change silently. tests/ checks the
# fingerprint below; changing PROFILES, LEAN_THRESHOLD or STRONG means bumping MODEL_VERSION on purpose.
MODEL_VERSION = "v1"
MODEL_FROZEN_ON = "2026-11-29"
MODEL_FINGERPRINT = "b6297f0b4751"


def model_fingerprint() -> str:
    import hashlib
    import json
    blob = json.dumps({"profiles": PROFILES, "lean": LEAN_THRESHOLD, "strong": STRONG}, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


# ---------------------------------------------------------------- sessions (US Eastern time)
# Defined once in sessions.py (also used by the backtest and the range model). These names are kept so
# the rest of the app reads the same. A call made before its due time is a preview and is remade then;
# the first call made at or after it is the official one, the only one that is graded.
DUE = {k: s.due for k, s in sessions.SPECS.items()}
due_time = sessions.due_time
deadline = sessions.deadline


def ny_window(day: dt.date) -> tuple[dt.datetime, dt.datetime]:
    return sessions.window("ny", day)


def asia_window(evening: dt.date) -> tuple[dt.datetime, dt.datetime]:
    return sessions.window("asia", evening)


def overnight_window(evening: dt.date) -> tuple[dt.datetime, dt.datetime]:
    return sessions.window("overnight", evening)


def sunday_window(sunday: dt.date) -> tuple[dt.datetime, dt.datetime]:
    return sessions.window("sunday", sunday)


def current_session(now: dt.datetime | None = None) -> dict:
    now = now or now_et()
    wd, t = now.weekday(), now.time()
    if wd == 5 or (wd == 6 and t < dt.time(18)) or (wd == 4 and t >= dt.time(17)):
        return {"name": "Weekend", "open": False}
    if dt.time(17) <= t < dt.time(18):
        return {"name": "Daily break", "open": False}
    # Exchange holiday: the evening reopen and the day belong to the next trade date; if that is closed, so is now.
    import trading_calendar
    td = trading_calendar.next_weekday(now.date()) if t >= dt.time(18) else now.date()
    st, holiday = trading_calendar.status(td)
    if st == "closed":
        return {"name": f"Holiday ({holiday})", "open": False}
    if t >= dt.time(18) or t < dt.time(2):
        start_day = now.date() if t >= dt.time(18) else now.date() - dt.timedelta(days=1)
        return {"name": "Asia", "open": True, "start": dt.datetime.combine(start_day, dt.time(18), ET)}
    if t < dt.time(8, 0):
        return {"name": "London", "open": True, "start": dt.datetime.combine(now.date(), dt.time(2), ET)}
    return {"name": "New York", "open": True, "start": dt.datetime.combine(now.date(), dt.time(8, 0), ET)}


def session_votes(kind: str, now: dt.datetime) -> list[dict]:
    """Extra votes that depend on which call we are making."""
    v = []
    if profile_for(kind, now) == "overnight":
        v.append(drift_vote())
    if kind == "ny":
        start = dt.datetime.combine(now.date() - dt.timedelta(days=3 if now.weekday() == 0 else 1), dt.time(18), ET)
        m = move_since("GC=F", start)
        if m is not None:
            v.append(vote("overnight", "Overnight move (Asia + London)", m / 0.006, 1.0,
                          f"Gold {pct(m)} since the 6pm ET reopen. In the backtest this was the strongest single "
                          f"signal: the overnight direction tends to carry through the New York session.", "price"))
    elif kind == "now":
        s = current_session(now)
        if s.get("open"):
            m = move_since("GC=F", s["start"])
            if m is not None:
                v.append(vote("session", f"{s['name']} session so far", m / 0.005, 1.0,
                              f"Gold {pct(m)} since the {s['name']} session began.", "price"))
    return v


TOKENS = ("PAXG-USD", "XAUT-USD")     # gold-backed crypto tokens: trade 24/7, so they price the weekend


def token_move(since: dt.datetime) -> float | None:
    """Average move of the gold tokens since `since` (None if neither has data)."""
    ms = [m for m in (move_since(t, since) for t in TOKENS) if m is not None]
    return sum(ms) / len(ms) if ms else None


def sunday_votes(snap: dict, friday_call: dict | None) -> list[dict]:
    v = []
    now = now_et()
    fri_close = dt.datetime.combine(now.date() - dt.timedelta(days=(now.weekday() - 4) % 7), dt.time(17), ET)
    tok = token_move(fri_close)
    if tok is not None:
        v.append(vote("tokens", "Gold tokens over the weekend (PAXG, XAUT)", tok / 0.004, 1.0,
                      f"Gold-backed tokens, which trade all weekend while futures are shut, are {pct(tok)} since "
                      f"Friday's 5pm close. In testing, their weekend move called the direction of the Sunday reopen "
                      f"right about 70% of the time.", "weekend"))
    btc = move_since("BTC-USD", fri_close)
    if btc is not None:
        v.append(vote("btc", "Bitcoin over the weekend", btc / 0.04, 0.75,
                      f"Bitcoin {pct(btc)} since Friday's close. Crypto trades all weekend, so it is the only live "
                      f"read on risk appetite and dollar liquidity while futures are shut.", "weekend"))
    if "gold" in snap and "last" in snap["gold"]:
        c = snap["gold"]["chg1"]
        v.append(vote("friday", "Friday's close", c / 0.012, 1.0,
                      f"Gold finished Friday {pct(c)}. Strong closes often see follow-through at the Sunday open.",
                      "weekend"))
    if friday_call:
        val = {"bullish": 0.6, "bearish": -0.6}.get(friday_call["lean"], 0)
        v.append(vote("fri_call", "Friday's New York call", val, 0.75,
                      f"Friday's NY call was {friday_call['lean']}"
                      + (f" and graded {friday_call['result']}." if friday_call.get("result") else "."), "weekend"))
    return v
