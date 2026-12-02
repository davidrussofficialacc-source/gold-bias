"""Times in phone notifications: New York time, plus your own time zone when the app knows it.

The app's Display switch (Record tab) saves your time zone and choice into your encrypted notes, under
"__settings__" ({"tz": "Asia/Manila", "tz_mode": "et" | "local" | "both"}). Each run reads it (configure), and
alert texts written by the cloud then say e.g. "08:00–17:00 ET (21:00–06:00 GMT+8)". Notifications always include
your time once it is known, because you can't tap a notification to switch: "My time" shows only your time,
anything else shows both. Sessions themselves stay in New York time (sessions.py).
"""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sessions import ET

SETTINGS_KEY = "__settings__"
_user: dict = {"zone": None, "mode": "both"}


def configure(notes: dict | None):
    s = (notes or {}).get(SETTINGS_KEY) or {}
    tz = s.get("tz") if isinstance(s, dict) else None
    try:
        zone = ZoneInfo(tz) if isinstance(tz, str) and tz and len(tz) < 64 else None
    except (ZoneInfoNotFoundError, ValueError):
        zone = None
    _user["zone"] = zone
    _user["mode"] = "local" if isinstance(s, dict) and s.get("tz_mode") == "local" else "both"


def _label(t: dt.datetime) -> str:
    """GMT+8, GMT+5:30, GMT-3 (zone abbreviations are ambiguous: Asia/Manila's is "PST")."""
    mins = int(t.utcoffset().total_seconds() // 60)
    h, m = divmod(abs(mins), 60)
    return f"GMT{'+' if mins >= 0 else '-'}{h}" + (f":{m:02d}" if m else "")


def _local(t: dt.datetime) -> dt.datetime | None:
    z = _user["zone"]
    if z is None:
        return None
    lo = t.astimezone(z)
    return None if lo.utcoffset() == t.astimezone(ET).utcoffset() else lo     # you're on New York time: no need


def at(t: dt.datetime, fmt: str = "%H:%M") -> str:
    """'07:35 ET', '07:35 ET (20:35 GMT+8)' or '20:35 GMT+8'."""
    et = f"{t.astimezone(ET):{fmt}} ET"
    lo = _local(t)
    if lo is None:
        return et
    mine = f"{lo:{fmt}} {_label(lo)}"
    return mine if _user["mode"] == "local" else f"{et} ({mine})"


def span(a: dt.datetime, b: dt.datetime, fmt: str = "%H:%M") -> str:
    """'08:00–17:00 ET', '08:00–17:00 ET (21:00–06:00 GMT+8)' or '21:00–06:00 GMT+8'."""
    et = f"{a.astimezone(ET):{fmt}}–{b.astimezone(ET):{fmt}} ET"
    la, lb = _local(a), _local(b)
    if la is None or lb is None:
        return et
    mine = f"{la:{fmt}}–{lb:{fmt}} {_label(lb)}"
    return mine if _user["mode"] == "local" else f"{et} ({mine})"
