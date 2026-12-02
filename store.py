"""SQLite log of every call, and grading once its session is over."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

import levels_test
from backup import session_check as backup_check
from data import ET, bar_count, now_et, price_at, session_bars

THIN_SESSION = 0.7     # fewer than 70% of the expected 15-minute bars: holiday, early close or data gap

DB = Path(__file__).parent / "data" / "gold_bias.db"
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
        # Append-only archive: every call that is NOT the graded one (previews that were superseded, and
        # re-runs after the official call). Nothing here is ever graded or deleted.
        c.execute("""CREATE TABLE IF NOT EXISTS call_versions (
            vid INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, day TEXT NOT NULL,
            created TEXT NOT NULL, archived TEXT NOT NULL, reason TEXT NOT NULL,
            lean TEXT NOT NULL, score REAL NOT NULL, payload TEXT NOT NULL)""")


# ---------------------------------------------------------------- the live record (append-only)
#
# One official call per (kind, day): the first call made at or after its due time (engine.DUE). Only it
# is graded. A call made before the due time is a preview; when the official one is made, the preview is
# moved to call_versions, never deleted. A re-run after the official call goes to call_versions and does
# not touch the official call. (Before 2026-11-29, re-runs replaced the published call; AUDIT_REPORT G1.)

GRADING = {"version": 1, "flat_band": 0.001, "neutral_band": 0.004,
           "ref": "open of the first 15m bar at/after max(session start, call time); Sunday: last price before Fri 17:00",
           "end": "close of the last 15m bar before session end"}


def _fingerprint(lean: str, score: float, payload: dict) -> str:
    """Hash of what the call said (not its write-up text, which the AI pass fills in later)."""
    import hashlib
    rng = {k: v for k, v in (payload.get("range") or {}).items() if k not in ("inside", "moved")} or None
    keep = {"lean": lean, "score": score, "votes": payload.get("votes"), "range": rng,
            "combined": payload.get("combined")}
    return hashlib.sha256(json.dumps(keep, sort_keys=True, default=str).encode()).hexdigest()[:16]


def unchanged(row: dict) -> bool | None:
    """True if what the call said still matches the fingerprint taken when it was made (None: no fingerprint)."""
    meta = row["payload"].get("meta") or {}
    if "fingerprint" not in meta:
        return None
    return meta["fingerprint"] == _fingerprint(row["lean"], row["score"], row["payload"])


def _is_official(row: dict, due: dt.datetime) -> bool:
    meta = row["payload"].get("meta") if isinstance(row.get("payload"), dict) else None
    if meta and "official" in meta:
        return bool(meta["official"])
    return dt.datetime.fromisoformat(row["created"]) >= due          # rows made before meta existed


def record_call(kind: str, day: dt.date, start: dt.datetime, end: dt.datetime, combined: dict, payload: dict,
                created: dt.datetime, due: dt.datetime, deadline: dt.datetime, trigger: str,
                model: dict) -> tuple[str, dict]:
    """Store a new call without ever overwriting an official one. Returns (status, row), status being
    'official', 'preview' or 'rerun' (kept in call_versions only)."""
    official = created >= due
    payload = dict(payload)
    payload["meta"] = {"official": official, "trigger": trigger, "due": due.isoformat(),
                       "created": created.isoformat(), "deadline": deadline.isoformat(),
                       "delayed": created > deadline,
                       "delay_min": round((created - due).total_seconds() / 60, 1) if official else None,
                       "model": model, "grading": GRADING["version"],
                       "fingerprint": _fingerprint(combined["lean"], combined["score"], payload)}
    with _lock, _conn() as c:
        cur = c.execute("SELECT * FROM calls WHERE kind=? AND day=?", (kind, day.isoformat())).fetchone()
        cur = _row(cur) if cur else None
        if cur and _is_official(cur, due):
            c.execute("""INSERT INTO call_versions (kind, day, created, archived, reason, lean, score, payload)
                         VALUES (?,?,?,?,?,?,?,?)""",
                      (kind, day.isoformat(), created.isoformat(), created.isoformat(), "re-run after the official call",
                       combined["lean"], combined["score"], json.dumps(payload)))
            vid = c.execute("SELECT last_insert_rowid()").fetchone()[0]
            return "rerun", {"vid": vid, "kind": kind, "day": day.isoformat(), "created": created.isoformat(),
                             "start": start.isoformat(), "end": end.isoformat(), "lean": combined["lean"],
                             "score": combined["score"], "payload": payload}
        if cur:
            c.execute("""INSERT INTO call_versions (kind, day, created, archived, reason, lean, score, payload)
                         VALUES (?,?,?,?,?,?,?,?)""",
                      (kind, day.isoformat(), cur["created"], created.isoformat(),
                       "preview superseded by the official call" if official else "preview superseded by a newer preview",
                       cur["lean"], cur["score"], json.dumps(cur["payload"])))
            c.execute("DELETE FROM calls WHERE id=?", (cur["id"],))
        c.execute("""INSERT INTO calls (kind, day, created, start, "end", lean, score, confidence, payload)
                     VALUES (?,?,?,?,?,?,?,?,?)""",
                  (kind, day.isoformat(), created.isoformat(), start.isoformat(), end.isoformat(),
                   combined["lean"], combined["score"], combined["confidence"], json.dumps(payload)))
    return ("official" if official else "preview"), get(kind, day)


def latest_rerun(kind: str) -> dict | None:
    with _conn() as c:
        r = c.execute("SELECT * FROM call_versions WHERE kind=? AND reason LIKE 're-run%' ORDER BY vid DESC LIMIT 1",
                      (kind,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["payload"] = json.loads(d["payload"])
    return d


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


def _row(r) -> dict:
    d = dict(r)
    d["payload"] = json.loads(d["payload"])
    return d


def pending_writeups() -> list[dict]:
    """Calls (and re-runs) published with a quick template write-up, waiting for the AI text."""
    with _conn() as c:
        rows = [dict(_row(r), table="calls") for r in c.execute(
            """SELECT * FROM calls WHERE payload LIKE '%"writeup_pending": true%' ORDER BY start DESC LIMIT 10""")]
        rows += [dict(_row(r), table="call_versions", id=r["vid"]) for r in c.execute(
            """SELECT * FROM call_versions WHERE payload LIKE '%"writeup_pending": true%' ORDER BY vid DESC LIMIT 4""")]
    return rows


def update_payload(cid: int, payload: dict, table: str = "calls"):
    """Only the write-up text and grading details are ever added this way; meta.fingerprint covers what
    the call said, so any later change to lean, score, votes or range would show up."""
    with _lock, _conn() as c:
        if table == "call_versions":
            c.execute("UPDATE call_versions SET payload=? WHERE vid=?", (json.dumps(payload), cid))
        else:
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
        rows = [_row(r) for r in c.execute("""SELECT kind, lean, result, payload FROM calls
                    WHERE day BETWEEN ? AND ? AND result IN ('win','loss','flat')""",
                                            (first.isoformat(), last.isoformat()))]
    if not rows:
        return None
    dirl = [r for r in rows if r["lean"] != "neutral"]           # neutral calls use another rule: counted apart
    neut = [r for r in rows if r["lean"] == "neutral"]
    count = lambda rs: (sum(r["result"] == "win" for r in rs), sum(r["result"] in ("win", "loss") for r in rs))
    w, n = count(dirl)
    per = {k: count([r for r in dirl if r["kind"] == k]) for k in LABELS}
    rng = [r["payload"]["range"]["inside"] for r in rows if "inside" in (r["payload"].get("range") or {})]
    return {"win": w, "n": n, "flat": sum(r["result"] == "flat" for r in dirl), "per": {k: v for k, v in per.items() if v[1]},
            "neutral_win": sum(r["result"] == "win" for r in neut), "neutral_n": len(neut),
            "range_inside": sum(rng), "range_n": len(rng)}


BRIEF_KEEP = ("combined", "votes", "range", "events", "inputs", "meta", "session_note", "grade", "gold_at_call",
              "path", "level_test")


def briefs(limit: int = 120) -> list[dict]:
    """Past official calls with what the Brief card needs (no options levels or research data), newest first.
    Published as briefs.enc and loaded by the app only when you look back."""
    with _conn() as c:
        rows = [_row(r) for r in c.execute("""SELECT id, kind, day, created, start, "end", lean, score, ref_price,
                    end_price, move, result, payload FROM calls ORDER BY start DESC LIMIT ?""", (limit,))]
    import sessions
    out = []
    for r in rows:
        p = r.pop("payload")
        due = sessions.due_time(r["kind"], dt.date.fromisoformat(r["day"]))
        if r["result"] == "unofficial" or not _is_official(dict(r, payload=p), due):   # same rule as grading
            continue
        w = p.get("writeup") or {}
        r["payload"] = {k: p[k] for k in BRIEF_KEEP if k in p}
        r["payload"]["writeup"] = {k: w.get(k) for k in ("headline", "summary", "watch", "source")}
        lv = p.get("levels") or {}
        r["payload"]["walls"] = {k: lv.get(k) for k in ("call_wall", "put_wall", "gamma_flip") if lv.get(k)}
        out.append(r)
    return out


def export_rows() -> list[dict]:
    """Every official call, oldest first, flattened for a spreadsheet (the app adds your journal notes)."""
    import sessions
    with _conn() as c:
        rows = [_row(r) for r in c.execute('SELECT * FROM calls ORDER BY start')]
    out = []
    for r in rows:
        p = r["payload"]
        if r["result"] == "unofficial" or not _is_official(r, sessions.due_time(r["kind"], dt.date.fromisoformat(r["day"]))):
            continue
        comb, m, rng, g = p.get("combined") or {}, p.get("meta") or {}, p.get("range") or {}, p.get("grade") or {}
        t = comb.get("tested") or {}
        out.append({"kind": r["kind"], "day": r["day"], "start": r["start"], "end": r["end"], "made": r["created"],
                    "lean": r["lean"], "score": r["score"], "grade": comb.get("grade"),
                    "backtest_hit": t.get("hit"), "backtest_subset": t.get("subset"),
                    "result": r["result"], "move_pct": round(r["move"] * 100, 3) if r["move"] is not None else None,
                    "ref_price": r["ref_price"], "end_price": r["end_price"],
                    "range_half": rng.get("half"), "range_low": rng.get("lo"), "range_high": rng.get("hi"),
                    "range_inside": rng.get("inside"), "thin_session": g.get("thin"),
                    "delayed": m.get("delayed"), "model": (m.get("model") or {}).get("version"),
                    "grading": m.get("grading"), "inputs": (p.get("inputs") or {}).get("status"),
                    "session_note": p.get("session_note")})
    return out


def sunday_evening_count() -> int:
    """Graded directional overnight/Asia calls whose session started on a Sunday evening (ROADMAP checkpoint)."""
    with _conn() as c:
        rows = c.execute("""SELECT day FROM calls WHERE kind IN ('overnight','asia') AND lean != 'neutral'
                            AND result IN ('win','loss','flat')""").fetchall()
    return sum(dt.date.fromisoformat(r["day"]).weekday() == 6 for r in rows)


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


def wilson(k: int, n: int, z: float = 1.96) -> list | None:
    """Wilson 95% interval for k of n (assumes independent calls; see RESEARCH_METHODOLOGY.md)."""
    if not n:
        return None
    p = k / n
    c = (p + z * z / (2 * n)) / (1 + z * z / n)
    h = z * (p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5 / (1 + z * z / n)
    return [round(c - h, 3), round(c + h, 3)]


def stats() -> dict:
    """Live record per call type. Directional (bullish/bearish) and neutral calls are graded by different
    rules, so they are reported separately; the top-level win/loss/flat/hit_rate are directional only.
    (Before 2026-11-29 they mixed neutral wins in; AUDIT_REPORT G2.)"""
    out = {}
    with _conn() as c:
        for kind in ("ny", "overnight", "asia", "sunday", "all"):
            q = "SELECT lean, result, COUNT(*) n FROM calls WHERE result IN ('win','loss','flat')"
            args: tuple = ()
            if kind != "all":
                q += " AND kind=?"
                args = (kind,)
            rows = list(c.execute(q + " GROUP BY lean, result", args))
            d = {"win": 0, "loss": 0, "flat": 0}
            nt = {"win": 0, "loss": 0}
            for r in rows:
                if r["lean"] == "neutral":
                    nt[r["result"]] = nt.get(r["result"], 0) + r["n"]
                else:
                    d[r["result"]] += r["n"]
            w, l, f = d["win"], d["loss"], d["flat"]
            calls = w + l + f
            out[kind] = {"win": w, "loss": l, "flat": f, "calls": calls,
                         "hit_rate": round(w / (w + l), 3) if (w + l) else None, "wilson": wilson(w, w + l),
                         "flat_share": round(f / calls, 3) if calls else None,
                         "neutral": {"n": nt["win"] + nt["loss"], "win": nt["win"], "loss": nt["loss"],
                                     "hit_rate": round(nt["win"] / (nt["win"] + nt["loss"]), 3)
                                     if nt["win"] + nt["loss"] else None,
                                     "rule": f"right if gold moved less than {GRADING['neutral_band'] * 100:.1f}%"}}
    return out


def outcome(lean: str, move: float, rules: dict = GRADING) -> str:
    """Grading rule v1. Directional: flat if |move| < flat_band, else win when gold moved the called way.
    Neutral: win if |move| < neutral_band. (Exactly at a band counts as outside it.)"""
    if lean == "neutral":
        return "win" if abs(move) < rules["neutral_band"] else "loss"
    if abs(move) < rules["flat_band"]:
        return "flat"
    return "win" if (move > 0) == (lean == "bullish") else "loss"


def grade_pending() -> int:
    """Grade every official call whose window has closed. Returns how many were graded."""
    now = now_et()
    with _conn() as c:
        rows = c.execute("SELECT * FROM calls WHERE result IS NULL").fetchall()
    graded = 0
    for r in rows:
        start, end = dt.datetime.fromisoformat(r["start"]), dt.datetime.fromisoformat(r["end"])
        created = dt.datetime.fromisoformat(r["created"])
        if now < end + dt.timedelta(minutes=20):
            continue
        p = json.loads(r["payload"])
        if (p.get("meta") or {}).get("official") is False:
            # A preview that was never replaced by an official call (the scheduled run failed): not graded.
            _set(r["id"], None, None, None, "unofficial")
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
        result = outcome(lean, move)
        _set(r["id"], ref[0], fin[0], move, result)
        graded += 1
        coverage = None
        if r["kind"] != "sunday":
            n_bars = bar_count("GC=F", ref[1], end)
            expected = (end - ref[1]).total_seconds() / 900
            coverage = round(n_bars / expected, 3) if n_bars is not None and expected > 0 else None
        p["grade"] = {"bar_coverage": coverage, "thin": coverage is not None and coverage < THIN_SESSION,
                      "version": GRADING["version"], "flat_band": GRADING["flat_band"],
                      "neutral_band": GRADING["neutral_band"], "graded_at": now.isoformat(),
                      "ref_price": ref[0], "ref_time": ref[1].isoformat(), "end_price": fin[0],
                      "end_time": fin[1].isoformat(), "move": move, "result": result,
                      "delayed": (p.get("meta") or {}).get("delayed", created > start and r["kind"] != "sunday")}
        if r["kind"] != "sunday":
            # Cross-check against a second source (backup.py): recorded next to the grade, never changes it.
            try:
                chk = backup_check(ref[1], end, move, lean, outcome)
            except Exception:
                chk = None
            if chk:
                p["grade"]["backup"] = chk
        bars = session_bars("GC=F", ref[1], end) if r["kind"] != "sunday" else None
        if bars is not None and len(bars):
            # Session replay for the brief: the 15-minute closes from the reference price to the end.
            p["path"] = {"t0": ref[1].isoformat(), "step_min": 15, "ref": round(ref[0], 1),
                         "c": [round(float(x), 1) for x in bars["Close"]],
                         "hi": round(float(bars["High"].max()), 1), "lo": round(float(bars["Low"].min()), 1)}
        if r["kind"] == "ny" and p.get("levels") and not p["levels"].get("error"):
            # Forward test of the options walls (levels_test.py): did they hold better than nearby decoys?
            lt = levels_test.evaluate(bars, ref[0], p["levels"], (p.get("range") or {}).get("half"))
            if lt:
                p["level_test"] = lt
        update_payload(r["id"], p)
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
                  f"Called {lean} for {r['day']}. Gold {ref[0]:,.1f} → {fin[0]:,.1f}.{size}"
                  + (" Thin session (holiday, early close or data gap): treat this result with care."
                     if p["grade"]["thin"] else ""))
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
            "ci95": round(1.96 * (0.25 / n) ** 0.5, 3) if n else None, "wilson": wilson(w, n)}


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
        honest = (model_stats.get("models", {}).get(kind) or {}).get("honest") or {}
        out[kind] = {**live, "tested": tested, "status": status, "strong": by["strong"], "weak": by["weak"],
                     "last20": _hit(rows[-20:]), "needed": MIN_LIVE,
                     # for the Record-tab chart: each graded directional call in order, and what "always bullish"
                     # would have scored on the same session under the same grading rule
                     "series": [{"day": r["day"], "r": r["result"][0],
                                 "ab": outcome("bullish", r["move"])[0] if r["move"] is not None else None}
                                for r in rows],
                     "tested_ab": honest.get("always_bullish_same")}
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
    # Options walls (levels_test.py): forward test, NY sessions only. Needs 30 touched walls to say anything.
    with _conn() as c:
        lt = [json.loads(r["payload"]).get("level_test") for r in c.execute(
            "SELECT payload FROM calls WHERE kind='ny' AND payload LIKE '%\"level_test\"%'")]
    s = levels_test.summarise([x for x in lt if x])
    walls = {"collected": s["walls"]["touched"], "needed": RESEARCH_MIN, "sessions": s["sessions"],
             "result": s if s["walls"]["touched"] >= RESEARCH_MIN else None, "so_far": s}
    return {"news": news, "red_folder": red, "walls": walls}


def _set(cid, ref, fin, move, result):
    with _lock, _conn() as c:
        c.execute("UPDATE calls SET ref_price=?, end_price=?, move=?, result=? WHERE id=?",
                  (ref, fin, move, result, cid))
