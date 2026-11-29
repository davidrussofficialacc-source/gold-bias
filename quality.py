"""Data quality for a call: which of the model's inputs are present, missing, stale or using a fallback.

Before 2026-11-29 a failed or missing input was simply dropped and the score re-weighted over what was left,
with nothing in the call saying so (AUDIT_REPORT D1, D2). Now every call carries `payload.inputs`, the app and
the notification show what's missing or old, and a call is refused (and retried) when there isn't enough to go on.

Staleness is judged from the time of each input's last price bar:
  - while gold is trading, near-24h markets (gold, silver, S&P futures) must be under 1.5 h old and the dollar
    index under 3 h;
  - markets with day-only hours (10y yield, VIX, TIP) and anything outside trading hours: under 100 h
    (covers a weekend plus a Monday holiday).
"""
from __future__ import annotations

import datetime as dt

# model input (vote key) -> where its data comes from in data.snapshot()
SOURCE = {"dxy": "dxy", "rates": "tnx", "vix": "vix", "equities": "es", "trend": "gold", "momentum": "gold",
          "gold_day": "gold", "silver": "silver", "overnight": "gold", "real": "real10"}
NAMES = {"dxy": "dollar", "rates": "10y yield", "real": "real yields", "vix": "VIX", "equities": "stocks",
         "trend": "trend", "momentum": "momentum", "gold_day": "gold's day", "silver": "silver",
         "overnight": "overnight move", "tokens": "gold tokens", "friday": "Friday's close", "btc": "Bitcoin",
         "fri_call": "Friday's NY call"}
OPTIONAL = {"news", "drift", "session", "pin"}        # untested, constant, or live-read only
INTRADAY_LIMIT_H = {"gold": 1.5, "silver": 1.5, "es": 1.5, "dxy": 3.0}
DAY_LIMIT_H = 100.0
MIN_WEIGHT = 0.5                                     # below this share of the model's weight: no call


class InsufficientData(Exception):
    """Not enough fresh inputs to make this call; it is retried on the next run."""


def age_hours(item: dict, now: dt.datetime) -> float | None:
    t = item.get("time")
    if not t:
        return None
    return (now - dt.datetime.fromisoformat(t)).total_seconds() / 3600


def source_status(snap: dict, src: str, now: dt.datetime, market_open: bool) -> tuple[str, float | None]:
    """'ok', 'stale', 'missing' (no data / fetch error), plus the age in hours when known."""
    item = snap.get(src) or {}
    if src == "real10":
        if item.get("fresh") and "last" in item:
            return "ok", None
        return ("fallback", None) if "last" in (snap.get("tip") or {}) else ("missing", None)
    if "last" not in item:
        return "missing", None
    age = age_hours(item, now)
    if age is None:
        return "ok", None
    limit = INTRADAY_LIMIT_H.get(src, DAY_LIMIT_H) if market_open else DAY_LIMIT_H
    return ("stale" if age > limit else "ok"), round(age, 1)


def assess(profile: dict, votes: list[dict], snap: dict, now: dt.datetime, market_open: bool) -> dict:
    """Compare the inputs this model needs (non-zero, non-optional profile weights) with the votes that were
    actually built, and check the age of each one's data."""
    expected = {k: abs(w) for k, w in profile.items() if w and k not in OPTIONAL}
    present = {v["key"] for v in votes}
    total = sum(expected.values()) or 1.0
    missing, stale, fallback, ages = [], [], [], {}
    usable = 0.0
    for k, w in expected.items():
        if k not in present:
            missing.append(k)
            continue
        src = SOURCE.get(k)
        status, age = source_status(snap, src, now, market_open) if src else ("ok", None)
        if age is not None:
            ages[k] = age
        if status == "stale":
            stale.append(k)
            continue
        if status == "fallback":
            fallback.append(k)
        usable += w
    gold = source_status(snap, "gold", now, market_open)[0] if "gold" in snap else "missing"
    share = round(usable / total, 3)
    status = ("insufficient" if gold != "ok" or share < MIN_WEIGHT
              else "degraded" if missing or stale else "ok")
    return {"status": status, "weight_available": share, "missing": missing, "stale": stale,
            "fallback": fallback, "ages_h": ages, "gold": gold, "checked_at": now.isoformat()}


def describe(q: dict) -> str:
    """Short human text, e.g. 'missing VIX; stale dollar (4.2 h old)'."""
    parts = []
    if q.get("missing"):
        parts.append("missing " + ", ".join(NAMES.get(k, k) for k in q["missing"]))
    if q.get("stale"):
        parts.append("stale " + ", ".join(f"{NAMES.get(k, k)} ({q['ages_h'].get(k, '?')} h old)" for k in q["stale"]))
    if q.get("gold") not in (None, "ok"):
        parts.append(f"gold price {q['gold']}")
    return "; ".join(parts)
