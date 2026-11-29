"""SQLite log of every call, and grading once its session is over."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

from data import ET, now_et, price_at

DB = Path(__file__).parent / "data" / "gold_bias.db"
FLAT_BAND = 0.001      # moves under 0.10% count as flat for a directional call
NEUTRAL_BAND = 0.004   # a neutral call is right if gold moved less than 0.40%
_lock = threading.Lock()


@contextmanager
def _conn():
    DB.parent.mkdir(exist_ok=True)
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init():
    with _lock, _conn() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS calls (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL, day TEXT NOT NULL,
            created TEXT NOT NULL, start TEXT NOT NULL, "end" TEXT NOT NULL,
            lean TEXT NOT NULL, score REAL NOT NULL, confidence REAL NOT NULL,
            payload TEXT NOT NULL,
            ref_price REAL, end_price REAL, move REAL, result TEXT,
            UNIQUE(kind, day))""")


def save(kind: str, day: dt.date, start: dt.datetime, end: dt.datetime, combined: dict, payload: dict, replace=False):
    with _lock, _conn() as c:
        verb = "INSERT OR REPLACE" if replace else "INSERT OR IGNORE"
        c.execute(f"""{verb} INTO calls (kind, day, created, start, "end", lean, score, confidence, payload)
                      VALUES (?,?,?,?,?,?,?,?,?)""",
                  (kind, day.isoformat(), now_et().isoformat(), start.isoformat(), end.isoformat(),
                   combined["lean"], combined["score"], combined["confidence"], json.dumps(payload)))


def _row(r) -> dict:
    d = dict(r)
    d["payload"] = json.loads(d["payload"])
    return d


def get(kind: str, day: dt.date) -> dict | None:
    with _conn() as c:
        r = c.execute("SELECT * FROM calls WHERE kind=? AND day=?", (kind, day.isoformat())).fetchone()
    return _row(r) if r else None


def latest(kind: str) -> dict | None:
    with _conn() as c:
        r = c.execute("SELECT * FROM calls WHERE kind=? ORDER BY start DESC LIMIT 1", (kind,)).fetchone()
    return _row(r) if r else None


def history(limit: int = 40) -> list[dict]:
    with _conn() as c:
        rows = c.execute("""SELECT id, kind, day, created, start, "end", lean, score, confidence,
                            ref_price, end_price, move, result FROM calls ORDER BY start DESC LIMIT ?""",
                         (limit,)).fetchall()
    return [dict(r) for r in rows]


def stats() -> dict:
    out = {}
    with _conn() as c:
        for kind in ("ny", "overnight", "asia", "sunday", "all"):
            q = "SELECT result, COUNT(*) n FROM calls WHERE result IN ('win','loss','flat')"
            args: tuple = ()
            if kind != "all":
                q += " AND kind=?"
                args = (kind,)
            rows = {r["result"]: r["n"] for r in c.execute(q + " GROUP BY result", args)}
            w, l, f = rows.get("win", 0), rows.get("loss", 0), rows.get("flat", 0)
            out[kind] = {"win": w, "loss": l, "flat": f,
                         "hit_rate": round(w / (w + l), 3) if (w + l) else None}
    return out


def grade_pending() -> int:
    """Grade every call whose window has closed. Returns how many were graded."""
    now = now_et()
    with _conn() as c:
        rows = c.execute("SELECT * FROM calls WHERE result IS NULL").fetchall()
    graded = 0
    for r in rows:
        start, end = dt.datetime.fromisoformat(r["start"]), dt.datetime.fromisoformat(r["end"])
        created = dt.datetime.fromisoformat(r["created"])
        if now < end + dt.timedelta(minutes=20):
            continue
        if r["kind"] == "sunday":
            ref = price_at("GC=F", start, "before")          # Friday's last price
        else:
            ref = price_at("GC=F", max(start, created), "after")
        fin = price_at("GC=F", end, "before")
        if not ref or not fin or fin[1] <= ref[1]:
            if now > end + dt.timedelta(days=3):
                _set(r["id"], None, None, None, "no data")
            continue
        move = fin[0] / ref[0] - 1
        lean = r["lean"]
        if lean == "neutral":
            result = "win" if abs(move) < NEUTRAL_BAND else "loss"
        elif abs(move) < FLAT_BAND:
            result = "flat"
        else:
            result = "win" if (move > 0) == (lean == "bullish") else "loss"
        _set(r["id"], ref[0], fin[0], move, result)
        graded += 1
    return graded


def _set(cid, ref, fin, move, result):
    with _lock, _conn() as c:
        c.execute("UPDATE calls SET ref_price=?, end_price=?, move=?, result=? WHERE id=?",
                  (ref, fin, move, result, cid))
