"""The session brief as a phone notification: the same content as the app's Brief card, in a few short lines.

Built only from the call (lean, votes, range, events, inputs, backtest record); it never adds a prediction.
The first line is what a collapsed notification shows, so it carries the most important facts.
"""
from __future__ import annotations

import datetime as dt

import usertime

LABELS = {"ny": "New York", "overnight": "Overnight", "asia": "Asia", "sunday": "Sunday gap"}
ARROW = {"bullish": "↗", "bearish": "↘", "neutral": "→"}
LONDON_UP = 0.56       # share of London sessions (02:00-08:00 ET) gold rose in, 2 years of hourly data (in-sample)


def short_name(v: dict) -> str:
    return v["name"].split(" (")[0]


def conviction(comb: dict, model_stats: dict) -> tuple[str, str]:
    """(label, record) e.g. ('low conviction', 'backtest 58% in-sample vs 53% always bullish')."""
    t, lean = comb.get("tested"), comb["lean"]
    if lean == "neutral":
        return "no clear lean", "factors roughly cancel out"
    if not t or not comb.get("grade"):
        return "not rated", "no backtest record attached"
    pc = lambda x: f"{round(x * 100)}%"
    if t.get("subset") == "sunday_evening":
        ab = t.get("always_bullish")
        return ("no tested edge" if ab is not None and ab >= t["hit"] else "Sunday-evening call",
                f"Sunday evenings: backtest {pc(t['hit'])} in-sample" + (f" vs {pc(ab)} always bullish" if ab is not None else ""))
    ab = (((model_stats.get("models") or {}).get(t.get("model") or "") or {}).get("honest") or {}).get("always_bullish_same")
    label = "higher conviction" if comb["grade"] == "strong" else "low conviction"
    return label, f"backtest {pc(t['hit'])} in-sample" + (f" vs {pc(ab)} always bullish" if ab is not None else "")


def notification(c: dict, model_stats: dict) -> tuple[str, str]:
    """(title, body) for a new call."""
    p, comb = c["payload"], c["payload"]["combined"]
    lean = comb["lean"]
    label, record = conviction(comb, model_stats)
    iso = dt.datetime.fromisoformat
    title = f"{LABELS.get(c['kind'], c['kind'])}: {lean.upper()} {ARROW[lean]} · {label}"

    when = usertime.span(iso(c["start"]), iso(c["end"]), "%a %H:%M" if c["kind"] == "sunday" else "%H:%M")
    lines = [f"{record} · {when}"]
    rng = p.get("range")
    if rng:
        lines.append(f"Range ±{rng['half']:.0f} ({rng['lo']:,.0f}–{rng['hi']:,.0f})"
                     + (" · widened for " + ", ".join(rng["widened_for"][:2]) if rng.get("widened_for") else ""))
    if c["kind"] == "overnight":
        # London (02:00-08:00 ET) is the second half of this session. No London call: none of the 9 tested ways
        # beat always-bullish (research/CANDIDATES.md), so only the window and that base rate are given.
        ls = iso(c["start"]) + dt.timedelta(hours=8)
        lines.append(f"London {usertime.span(ls, ls + dt.timedelta(hours=6))}: no call "
                     f"(gold rose in ~{round(LONDON_UP * 100)}% of London sessions)")
    sign = 1 if lean == "bullish" else -1 if lean == "bearish" else 0
    votes = sorted(p.get("votes") or [], key=lambda v: -abs(v["value"] * v["weight"]))
    if sign:
        pro = [short_name(v) for v in votes if v["value"] * sign > 0.05][:2]
        con = [short_name(v) for v in votes if v["value"] * sign < -0.05][:2]
        if pro:
            lines.append("For: " + ", ".join(pro))
        lines.append("Against: " + (", ".join(con) if con else "nothing in the model"))
    events = [e for e in p.get("events") or [] if e.get("impact") == "High"]
    if events:
        lines.append("Data: " + "; ".join(f"{e['title']} {usertime.at(iso(e['time']))}" for e in events[:3]))
    if p.get("session_note"):
        lines.append("📅 " + p["session_note"])
    q = p.get("inputs") or {}
    if q.get("status") == "degraded":
        lines.append(f"⚠ Incomplete data: {q.get('text')}")
    m = p.get("meta") or {}
    if m.get("official") is False:
        lines.append(f"Preview: remade at {usertime.at(iso(m['due']))}")
    elif m.get("delayed"):
        lines.append("Delayed: made after the session started")
    return title, "\n".join(lines)
