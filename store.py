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
        # Everything the phone should be told about: new calls, graded results, failures, drift warnings.
        # `seq` only grows, so the phone remembers the last one it showed. `key` stops duplicates.
        c.execute("""CREATE TABLE IF NOT EXISTS alerts (
            seq INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT UNIQUE NOT NULL, at TEXT NOT NULL,
            kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL)""")


LABELS = {"ny": "New York", "overnight": "Overnight", "asia": "Asia", "sunday": "Sunday gap"}


def add_alert(key: str, kind: str, title: str, body: str) -> bool:
    """kind: call | result | problem | drift. Returns False if this key was already alerted."""
    with _lock, _conn() as c:
        cur = c.execute("INSERT OR IGNORE INTO alerts (key, at, kind, title, body) VALUES (?,?,?,?,?)",
                        (key, now_et().isoformat(), kind, title, body))
        return cur.rowcount == 1


def alerts(limit: int = 30) -> list[dict]:
    with _conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM alerts ORDER BY seq DESC LIMIT ?", (limit,))]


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


def pending_writeups() -> list[dict]:
    """Calls published with a quick template write-up, waiting for the AI text."""
    with _conn() as c:
        rows = c.execute("""SELECT * FROM calls WHERE payload LIKE '%"writeup_pending": true%'
                            ORDER BY start DESC LIMIT 10""").fetchall()
    return [_row(r) for r in rows]


def update_payload(cid: int, payload: dict):
    with _lock, _conn() as c:
        c.execute("UPDATE calls SET payload=? WHERE id=?", (json.dumps(payload), cid))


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
                            ref_price, end_price, move, result, payload FROM calls ORDER BY start DESC LIMIT ?""",
                         (limit,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        rng = json.loads(d.pop("payload")).get("range")
        d["range"] = {k: rng.get(k) for k in ("half", "lo", "hi", "inside", "moved")} if rng else None
        out.append(d)
    return out


def week_summary(first: dt.date, last: dt.date) -> dict | None:
    """Graded calls whose day is in [first, last]: overall and per type, plus how often the range held."""
    with _conn() as c:
        rows = [_row(r) for r in c.execute("""SELECT kind, result, payload FROM calls
                    WHERE day BETWEEN ? AND ? AND result IN ('win','loss','flat')""",
                                            (first.isoformat(), last.isoformat()))]
    if not rows:
        return None
    count = lambda rs: (sum(r["result"] == "win" for r in rs), sum(r["result"] in ("win", "loss") for r in rs))
    w, n = count(rows)
    per = {k: count([r for r in rows if r["kind"] == k]) for k in LABELS}
    rng = [r["payload"]["range"]["inside"] for r in rows if "inside" in (r["payload"].get("range") or {})]
    return {"win": w, "n": n, "flat": sum(r["result"] == "flat" for r in rows), "per": {k: v for k, v in per.items() if v[1]},
            "range_inside": sum(rng), "range_n": len(rng)}


def range_stats() -> dict:
    """Live: how often sessions closed inside their expected range, per call type (target ~70%)."""
    out = {}
    with _conn() as c:
        rows = [_row(r) for r in c.execute("SELECT kind, payload FROM calls WHERE result IS NOT NULL")]
    for kind in ("ny", "overnight", "asia", "all"):
        hits = [r["payload"]["range"]["inside"] for r in rows
                if (kind == "all" or r["kind"] == kind) and "inside" in (r["payload"].get("range") or {})]
        out[kind] = {"inside": sum(hits), "n": len(hits), "rate": round(sum(hits) / len(hits), 3) if hits else None}
    return out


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
        p = json.loads(r["payload"])
        rng, size = p.get("range"), ""
        if rng:
            # The range is about size: did the session close within ±half of where it started?
            rng["inside"] = abs(fin[0] - ref[0]) <= rng["half"]
            rng["moved"] = round(fin[0] - ref[0], 1)
            update_payload(r["id"], p)
            size = (f" Stayed inside the expected range (±{rng['half']:.0f})." if rng["inside"] else
                    f" Moved {abs(rng['moved']):.0f} points, beyond the expected ±{rng['half']:.0f}.")
        add_alert(f"result:{r['id']}", "result",
                  f"{LABELS.get(r['kind'], r['kind'])} call: {result.upper()} {move * 100:+.2f}%",
                  f"Called {lean} for {r['day']}. Gold {ref[0]:,.1f} → {fin[0]:,.1f}.{size}")
    return graded


# ---------------------------------------------------------------- live record vs the backtest

MIN_LIVE = 15          # graded calls needed before live accuracy is judged against the test


def _graded(kind: str | None = None) -> list[dict]:
    q = "SELECT id, kind, day, lean, result, move, payload FROM calls WHERE result IN ('win','loss','flat')"
    args: tuple = ()
    if kind:
        q += " AND kind=?"
        args = (kind,)
    with _conn() as c:
        rows = [_row(r) for r in c.execute(q + " ORDER BY start", args)]
    return rows


def _hit(rows: list[dict]) -> dict:
    w = sum(r["result"] == "win" for r in rows)
    l = sum(r["result"] == "loss" for r in rows)
    n = w + l
    return {"hit": round(w / n, 3) if n else None, "n": n,
            "ci95": round(1.96 * (0.25 / n) ** 0.5, 3) if n else None}


def live_vs_tested(model_stats: dict) -> dict:
    """Per call type: live hit rate overall, by strong/weak and over the last 20, next to the tested rate.
    status: too_early | on_track | below_tested (live is clearly worse: its 95% upper bound is under the
    tested rate) | above_tested."""
    out = {}
    for kind in LABELS:
        rows = [r for r in _graded(kind) if r["lean"] != "neutral"]
        tested = (model_stats.get("models", {}).get(kind) or {}).get("all", {}).get("hit")
        live = _hit(rows)
        by = {g: _hit([r for r in rows if (r["payload"].get("combined") or {}).get("grade") == g]) for g in ("strong", "weak")}
        if live["n"] < MIN_LIVE or tested is None:
            status = "too_early"
        elif live["hit"] + live["ci95"] < tested:
            status = "below_tested"
        elif live["hit"] - live["ci95"] > tested:
            status = "above_tested"
        else:
            status = "on_track"
        out[kind] = {**live, "tested": tested, "status": status, "strong": by["strong"], "weak": by["weak"],
                     "last20": _hit(rows[-20:]), "needed": MIN_LIVE}
    return out


# ---------------------------------------------------------------- research log (news + data releases)

RESEARCH_MIN = 30      # graded calls before a split is worth looking at


def research_status() -> dict:
    """Is the news factor, or a big US data release inside the session, related to whether calls work?
    Uses what every call records in payload['research']. Shows progress until there is enough data."""
    rows = [r for r in _graded() if r["lean"] != "neutral" and r["payload"].get("research")]
    def split(pred):
        a = [r for r in rows if pred(r)]
        b = [r for r in rows if not pred(r)]
        return {"yes": _hit(a), "no": _hit(b)}
    sign = lambda r: 1 if r["lean"] == "bullish" else -1
    with_news = [r for r in rows if r["payload"]["research"].get("news_score") is not None]
    news = {"collected": len(with_news), "needed": RESEARCH_MIN,
            # does the call work better when the news agreed with it?
            "agree": split(lambda r: (r["payload"]["research"].get("news_score") or 0) * sign(r) > 0.05)
            if len(with_news) >= RESEARCH_MIN else None}
    red = {"collected": len(rows), "needed": RESEARCH_MIN,
           # does the call work worse when a high-impact US release lands inside its session?
           "high_impact": split(lambda r: bool(r["payload"]["research"].get("high_impact")))
           if len(rows) >= RESEARCH_MIN else None}
    return {"news": news, "red_folder": red}


def _set(cid, ref, fin, move, result):
    with _lock, _conn() as c:
        c.execute("UPDATE calls SET ref_price=?, end_price=?, move=?, result=? WHERE id=?",
                  (ref, fin, move, result, cid))
