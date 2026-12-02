"""Local web app: makes the scheduled calls, grades them, serves the dashboard.

Run:  python server.py   then open http://127.0.0.1:8077
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import hmac
import html
import os
import threading
import time
import traceback
import urllib.parse
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from dotenv import dotenv_values
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse, PlainTextResponse,
                               RedirectResponse)
from fastapi.staticfiles import StaticFiles

import ai  # noqa: E402
import backup  # noqa: E402
import brief  # noqa: E402
import data  # noqa: E402
import engine  # noqa: E402
import levels_test  # noqa: E402
import quality  # noqa: E402
import ranges  # noqa: E402
import sessions  # noqa: E402
import store  # noqa: E402
import trading_calendar  # noqa: E402
import usertime  # noqa: E402
from data import ET, now_et  # noqa: E402

ROOT = Path(__file__).parent


@asynccontextmanager
async def lifespan(_app):
    store.init()
    threading.Thread(target=scheduler, daemon=True).start()
    st = ai.status()
    log(f"started; AI {'on: ' + st['label'] + ' (' + st['model'] + ')' if st['enabled'] else 'off (no API key in .env)'}")
    yield


app = FastAPI(title="Gold Bias", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
_fail: dict = {}


# ---------------------------------------------------------------- password (only when APP_PASSWORD is set)

COOKIE = "gb_session"
OPEN_PATHS = {"/login", "/manifest.webmanifest", "/sw.js"}


def app_password() -> str:
    return (dotenv_values(ROOT / ".env").get("APP_PASSWORD") or "").strip()


def session_token(pw: str) -> str:
    # Changing the password signs every device out.
    return hmac.new(pw.encode(), b"gold-bias-session-v1", hashlib.sha256).hexdigest()


@app.middleware("http")
async def require_login(request: Request, call_next):
    pw = app_password()
    path = request.url.path
    if not pw or path in OPEN_PATHS or path.startswith("/static/"):
        return await call_next(request)
    if hmac.compare_digest(request.cookies.get(COOKIE, ""), session_token(pw)):
        return await call_next(request)
    if path.startswith("/api/"):
        return JSONResponse({"error": "login required"}, status_code=401)
    return RedirectResponse("/login", status_code=303)


LOGIN_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#0d0e10"><link rel="manifest" href="/manifest.webmanifest">
<link rel="apple-touch-icon" href="/static/apple-touch-icon.png"><title>Gold Bias - sign in</title>
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0d0e10;color:#ebe8e1;
font:15px/1.4 "Segoe UI",system-ui,-apple-system,sans-serif}form{width:min(320px,86vw);display:grid;gap:14px}
.b{display:flex;align-items:center;gap:10px;font-weight:650;font-size:20px;margin-bottom:6px}
.b i{width:12px;height:12px;border-radius:50%;background:#d6a940;box-shadow:0 0 14px #d6a940}
input,button{font:inherit;padding:13px 14px;border-radius:9px;border:1px solid #262a30;background:#15171a;color:inherit}
input:focus{outline:none;border-color:#d6a940}button{background:#d6a940;color:#15171a;border:0;font-weight:650;cursor:pointer}
p{margin:0;color:#e5584f;font-size:13px}</style></head><body>
<form method="post" action="/login"><div class="b"><i></i>Gold Bias</div>
<input type="password" name="password" placeholder="Password" autocomplete="current-password" autofocus required>
<button type="submit">Sign in</button>{error}</form></body></html>"""


@app.get("/login", response_class=HTMLResponse)
def login_page():
    return LOGIN_PAGE.replace("{error}", "")


@app.post("/login")
async def login(request: Request):
    pw = app_password()
    form = urllib.parse.parse_qs((await request.body()).decode())
    given = (form.get("password") or [""])[0]
    if not pw or hmac.compare_digest(given.encode(), pw.encode()):
        resp = RedirectResponse("/", status_code=303)
        if pw:
            https = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
            resp.set_cookie(COOKIE, session_token(pw), max_age=180 * 24 * 3600, httponly=True,
                            secure=https, samesite="lax")
        return resp
    await asyncio.sleep(1.5)  # slow down password guessing
    return HTMLResponse(LOGIN_PAGE.replace("{error}", f"<p>{html.escape('Wrong password.')}</p>"), status_code=401)


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(ROOT / "static" / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/sw.js")
def service_worker():
    return FileResponse(ROOT / "static" / "sw.js", media_type="application/javascript",
                        headers={"Cache-Control": "no-cache"})
_gen_lock = threading.Lock()
log_lines: list[str] = []


def log(msg: str):
    line = f"{now_et():%Y-%m-%d %H:%M:%S} ET  {msg}"
    # GitHub Actions logs of a public repo are public, and these lines name the calls (lean, score). In the cloud
    # they only go into log_lines, which is published encrypted; locally they're printed as before.
    if os.environ.get("GITHUB_ACTIONS") != "true":
        print(line, flush=True)
    log_lines.append(line)
    del log_lines[:-100]


# ---------------------------------------------------------------- making calls

def window_for(kind: str, day: dt.date):
    return {"ny": engine.ny_window, "overnight": engine.overnight_window, "asia": engine.asia_window,
            "sunday": engine.sunday_window}[kind](day)


def relevant_events(events: list[dict], start: dt.datetime, end: dt.datetime) -> list[dict]:
    return [e for e in events if start - dt.timedelta(hours=1) <= dt.datetime.fromisoformat(e["time"]) <= end]


def upcoming_events() -> list[dict]:
    now = now_et()
    return [e for e in data.calendar() if dt.datetime.fromisoformat(e["time"]) >= now - dt.timedelta(hours=12)][:14]


def make_call(kind: str, day: dt.date, replace: bool = False, trigger: str = "schedule") -> dict:
    """Make a call. `replace` asks for a fresh one even if this day's call exists; the store decides
    whether it becomes the official call (first one at/after the due time), replaces a preview, or is
    kept as a re-run beside the official call, which is never overwritten (store.record_call)."""
    with _gen_lock:
        if not replace and store.get(kind, day):
            return store.get(kind, day)
        log(f"making {kind} call for {day}")
        now = now_et()
        start, end = window_for(kind, day)
        snap, levels = data.snapshot(), data.gold_levels()
        # Fast mode (cloud runs): use the last AI news read instead of waiting on Gemini, which can take
        # minutes when it's busy. The AI write-up is filled in by finish_writeups() right after publishing.
        news = ai.score_news(data.headlines(), upcoming_events(), force=AI_INLINE, max_age=12 * 3600)
        nv = engine.news_vote(news["news_score"], news.get("themes", ""))
        if kind == "sunday":
            fri = store.get("ny", day - dt.timedelta(days=2))
            votes = [v for v in engine.macro_votes(snap, levels) if v["key"] in ("trend", "momentum")]
            votes += engine.sunday_votes(snap, fri)
        else:
            votes = engine.macro_votes(snap, levels) + engine.session_votes(kind, now)
            gd = engine.gold_day_vote(snap)
            if gd:
                votes.append(gd)
        if nv:
            votes.append(nv)
        votes = engine.apply_profile(votes, kind, now)
        # Which of the model's inputs actually made it, and how old their data is. Too little: no call (the
        # caller logs it, alerts, and the next run retries) rather than a call built on a fraction of its inputs.
        inputs = quality.assess(engine.PROFILES[engine.profile_for(kind, now)], votes, snap, now,
                                engine.current_session(now).get("open", False))
        inputs["text"] = quality.describe(inputs)
        if inputs["status"] == "insufficient":
            raise quality.InsufficientData(f"not enough fresh data for the {kind} call "
                                           f"({quality.describe(inputs) or 'too few inputs'})")
        combined = engine.rate(engine.combine(votes), kind, now, day=day)
        evs = relevant_events(data.calendar(), start, end)
        pos = data.positioning()
        extra = "" if pos.get("error") else (
            f"Context, not a vote (no predictive value in backtests): CFTC hedge-fund net long in gold is "
            f"{pos['net_pct_oi']}% of open interest as of {pos['date']}, {pos['rank_3y']}th percentile of the "
            f"last 3 years, {pos['week_change_pct_oi']:+} pts on the week.")
        if kind == "sunday" and "gold" in snap and "last" in snap["gold"]:
            # Typical size from the backtest: weekends after a big Friday move (>= 0.6%) moved more.
            gs = engine.MODEL_STATS.get("models", {}).get("sunday", {}).get("gap_size")
            if gs:
                big = abs(snap["gold"].get("chg1", 0)) * 100 >= gs["big_friday_threshold_pct"]
                gap = snap["gold"]["last"] * gs["big_friday_pct" if big else "quiet_friday_pct"] / 100
            else:
                gap = snap["gold"]["last"] * (0.0015 + 0.0025 * abs(combined["score"]))
            combined["gap_points"] = round(gap, 1)
            extra += (f"\nTypical gap size for a weekend like this (median in testing): about {gap:.0f} points. "
                      f"The direction comes from the gold tokens' weekend move.")
        rng = ranges.session_range(kind, snap.get("gold", {}).get("last"), engine.MODEL_STATS, evs)
        if rng:
            extra += "\n" + ranges.describe(rng)
        note = sessions.holiday_note(kind, day)          # e.g. Christmas Eve: the exchange stops early
        if note:
            extra += f"\n{note}"
        writeup = ai.write_call(kind, combined, votes, levels, news, evs, extra, use_ai=AI_INLINE)
        # Recorded with every call so the untestable inputs can be tested once enough calls are graded.
        research = {"news_score": news.get("news_score"), "news_source": news.get("source"),
                    "news_provider": news.get("provider"),
                    "high_impact": [e["title"] for e in evs if e.get("impact") == "High"],
                    "medium_impact": [e["title"] for e in evs if e.get("impact") == "Medium"],
                    "atm_iv": (levels or {}).get("atm_iv"), "expected_move": (levels or {}).get("expected_move")}
        payload = {"session_note": note, "combined": combined, "votes": votes, "writeup": writeup, "levels": levels,
                   "events": evs, "news_themes": news.get("themes"), "news_source": news.get("source"),
                   "gold_at_call": snap.get("gold", {}).get("last"), "research": research, "range": rng,
                   "inputs": inputs}
        if inputs["status"] == "degraded":
            extra += f"\nData note: {quality.describe(inputs)}. The call was made from the remaining inputs."
        if writeup["source"] == "template" and not AI_INLINE:
            payload.update(writeup_pending=True, writeup_extra=extra)
        model = {"version": engine.MODEL_VERSION, "fingerprint": engine.model_fingerprint(),
                 "frozen": engine.model_fingerprint() == engine.MODEL_FINGERPRINT}
        status, saved = store.record_call(kind, day, start, end, combined, payload, created=now_et(),
                                          due=engine.due_time(kind, day), deadline=engine.deadline(kind, day),
                                          trigger=trigger, model=model)
        log(f"{kind} call for {day} ({status}): {combined['lean']} ({combined['score']:+.2f}), "
            f"write-up by {writeup['source']}")
        if status != "rerun":
            call_alert(saved)
        pipeline_ok(kind)
        return dict(saved, status=status)


AI_INLINE = True        # local server: AI inline. cloud_run sets False so calls publish without waiting.

# Pipeline status, published with the state (cloud_run keeps it in data/pipeline.json between runs). A run
# that crashes publishes nothing, so the app also judges health by how old the published data is.
PIPE: dict = {}


def pipeline_error(where: str, err: Exception | str):
    PIPE["last_error"] = {"at": now_et().isoformat(), "where": where, "error": str(err)[:200]}


def price_crosscheck(now: dt.datetime):
    """Compare Yahoo's gold futures with the backup gold-token price (backup.py) and warn, at most once a day per
    kind of problem, when Yahoo is late or the two disagree. The result shows in System status."""
    res = backup.crosscheck(data.history("GC=F", "5d", "15m", ttl=120), now)
    PIPE["crosscheck"] = res
    if res["status"] in ("yahoo late", "disagree"):
        store.add_alert(f"crosscheck:{res['status']}:{now.date().isoformat()}", "problem",
                        "Gold price: Yahoo looks late" if res["status"] == "yahoo late"
                        else "Gold price: sources disagree", res["note"])


def pipeline_ok(what: str):
    """The same kind of step worked again (e.g. an Asia call after 'asia run' failed): mark the last problem as
    resolved, so System status stops showing an old failure as if it were current. The record itself is kept."""
    e = PIPE.get("last_error")
    if e and not e.get("resolved_at") and e.get("where", "").split(" ")[0] == what.split(" ")[0]:
        e["resolved_at"] = now_et().isoformat()


def data_health(snap: dict) -> dict:
    """Which market inputs failed to download, or are old, at this run (quality.py rules)."""
    now, open_ = now_et(), engine.current_session().get("open", False)
    out = {"failed": [], "stale": []}
    for k in ("gold", "silver", "dxy", "tnx", "vix", "tip", "es"):
        st, age = quality.source_status(snap, k, now, open_)
        if st == "missing":
            out["failed"].append(k)
        elif st == "stale":
            out["stale"].append(f"{k} ({age} h)")
    # Bars dropped as impossible by data.clean_bars (duplicates, zero prices, high below low...)
    out["cleaned"] = [f"{t} {iv}: {r.get('duplicates', 0)} duplicate, {r.get('invalid', 0)} invalid"
                      + (", out of order" if r.get("out_of_order") else "")
                      for (t, iv), r in data.BAR_ISSUES.items()
                      if r.get("duplicates") or r.get("invalid") or r.get("out_of_order")]
    return out


def finish_writeups(refresh_news: bool = False) -> int:
    """Second pass of a cloud run: fresh AI news read, then the AI write-up for each call published with
    a template. The call itself (lean, score, votes) never changes here, only its text."""
    pending = store.pending_writeups()
    if not pending and not refresh_news:
        return 0
    news = ai.score_news(data.headlines(), upcoming_events(), force=True)
    data._cache.pop("live", None)
    done = 0
    for c in pending:
        p = c["payload"]
        w = ai.write_call(c["kind"], p["combined"], p["votes"], p.get("levels") or {}, news, p.get("events") or [],
                          p.get("writeup_extra", ""))
        if w["source"] == "template":
            continue                       # AI still unavailable: keep the template, try again next run
        p["writeup"] = w
        p.pop("writeup_pending", None)
        store.update_payload(c["id"], p, c.get("table", "calls"))
        done += 1
    log(f"AI pass: news by {news.get('provider') or news.get('source')}, {done} of {len(pending)} write-up(s) done")
    return done or (1 if refresh_news else 0)


def call_alert(c: dict):
    """The phone notification for a new call is its brief (brief.py): lean and conviction in the title,
    record, session, range, factors for/against, data releases and warnings in the expanded text."""
    title, body = brief.notification(c, engine.MODEL_STATS)
    store.add_alert(f"call:{c['id']}", "call", title, body)


def ensure(kind: str, day: dt.date, due: dt.datetime | None = None):
    """Make the call if it doesn't exist. A call made early (a manual run before `due`) is only a
    preview: once its scheduled time arrives it is remade with the data available then."""
    key = (kind, day)
    if time.time() - _fail.get(key, 0) < 600:
        return
    have = store.get(kind, day)
    early = bool(have and due and now_et() >= due and not store._is_official(have, due))
    if have and not early:
        return
    try:
        if early:
            log(f"{kind} call for {day} was made early; remaking it at its scheduled time")
        late = now_et() > engine.deadline(kind, day)
        make_call(kind, day, replace=early, trigger="catch-up" if late else "schedule")
    except Exception as e:
        _fail[key] = time.time()
        pipeline_error(f"{kind} call", e)
        log(f"{kind} call for {day} failed:\n{traceback.format_exc(limit=3)}")
        store.add_alert(f"failed:{kind}:{day}", "problem", f"{store.LABELS.get(kind, kind)} call failed",
                        f"Couldn't make the {day} call: {str(e)[:120] or type(e).__name__}. It will keep retrying.")


def health_alerts():
    """Warn once when live accuracy is clearly below the backtest, or the monthly re-test flags a model."""
    month = now_et().strftime("%Y-%m")
    for kind, s in store.live_vs_tested(engine.MODEL_STATS).items():
        if s["status"] == "below_tested":
            store.add_alert(f"drift:{kind}:{month}", "drift", f"{store.LABELS[kind]} calls below their test",
                            f"Live {round(s['hit'] * 100)}% over {s['n']} calls vs {round(s['tested'] * 100)}% in testing. "
                            f"Treat these calls with extra caution.")
    for w in engine.MODEL_STATS.get("warnings", []):
        store.add_alert(f"retest:{engine.MODEL_STATS.get('tested_to')}:{w['kind']}", "drift",
                        f"Re-test: {store.LABELS.get(w['kind'], w['kind'])} model weakened", w["text"])


def range_alerts(now: dt.datetime):
    """Once per call: tell the phone when gold has moved beyond the session's expected range. Only the
    session in focus (the live call ending soonest), so Asia and overnight don't both fire at night.
    Tested 2024-2026 (scratch breaks.py): a break happens in ~40% of sessions; afterwards gold finished
    outside the range ~2 in 3 times, but kept going further only ~50% of the time (a coin flip)."""
    live = []
    for k in ("ny", "overnight", "asia"):
        c = store.latest(k)
        if not c or c.get("result") or not c["payload"].get("range"):
            continue
        s, e = dt.datetime.fromisoformat(c["start"]), dt.datetime.fromisoformat(c["end"])
        if s <= now < e:
            live.append((e, c))
    if not live:
        return
    end, c = min(live, key=lambda x: x[0])
    rng = c["payload"]["range"]
    start = max(dt.datetime.fromisoformat(c["start"]), dt.datetime.fromisoformat(c["created"]))
    ref = data.price_at("GC=F", start, "after")
    g = data.snapshot().get("gold", {})
    px, t = g.get("last"), g.get("time")
    if not ref or not px or not t or now - dt.datetime.fromisoformat(t) > dt.timedelta(minutes=40):
        return
    move = px - ref[0]
    if abs(move) <= rng["half"]:
        return
    lo, hi = ref[0] - rng["half"], ref[0] + rng["half"]
    store.add_alert(
        f"break:{c['id']}", "break",
        f"{store.LABELS.get(c['kind'], c['kind'])}: gold broke {'above' if move > 0 else 'below'} the range",
        f"Gold {px:,.1f}, {move:+.0f} since {usertime.at(ref[1])} (range ±{rng['half']:.0f}: "
        f"{lo:,.0f}–{hi:,.0f}). In testing, after a break like this gold finished the session outside the range "
        f"about 2 in 3 times, but whether it kept going further was a coin flip.")


def upcoming_calls(now: dt.datetime, n: int = 6) -> list[dict]:
    """The next scheduled calls (kind, day, due), skipping weekends and exchange holidays."""
    out = []
    for i in range(0, 14):
        day = now.date() + dt.timedelta(days=i)
        for kind in ("ny", "sunday", "overnight", "asia"):
            due = engine.due_time(kind, day)
            if sessions.has_session(kind, day) and due > now:
                out.append({"kind": kind, "day": day.isoformat(), "due": due.isoformat()})
    return sorted(out, key=lambda x: x["due"])[:n]


QUIET_KIND = {"ny": "ny", "overnight": "evening", "asia": "evening", "sunday": "sunday"}


def quiet_slots(now: dt.datetime, days: int = 35) -> list[str]:
    """'YYYY-MM-DD|ny' / '|evening' / '|sunday' slots where weekday rules would expect a call but a holiday means
    none comes. The phone reads this so its missing-call watchdog stays quiet on holidays."""
    out = []
    for i in range(days):
        day = now.date() + dt.timedelta(days=i)
        for kind in ("ny", "overnight", "sunday"):
            if day.weekday() in sessions.SPECS[kind].start_days and not sessions.has_session(kind, day):
                out.append(f"{day.isoformat()}|{QUIET_KIND[kind]}")
    return out


def holiday_alerts(now: dt.datetime):
    """One heads-up, up to 3 days ahead, for each day the gold market is closed."""
    for i in range(1, 4):
        day = now.date() + dt.timedelta(days=i)
        st, name = trading_calendar.status(day)
        if st != "closed" or day.weekday() >= 5:
            continue
        nxt = next((c for c in upcoming_calls(dt.datetime.combine(day, dt.time(0), ET), 1)), None)
        store.add_alert(f"holiday:{day.isoformat()}", "holiday", f"Gold market closed {day:%a %b} {day.day} ({name})",
                        f"No New York call that day and no overnight/Asia call the evening before."
                        + (f" Next call: {store.LABELS[nxt['kind']]} {usertime.at(dt.datetime.fromisoformat(nxt['due']), '%a %H:%M')}."
                           if nxt else ""))


LEVELS_FILE = ROOT / "data" / "levels_last.json"     # the walls as of the last "levels changed" alert
LEVEL_KEYS = {"call_wall": "Call wall", "put_wall": "Put wall", "gamma_flip": "Gamma flip"}


def levels_alert(now: dt.datetime, lv: dict | None = None):
    """Once a day at most: the options walls moved enough (0.3% of price) that a TradingView script copied earlier
    is out of date. The first run only records the levels."""
    import json
    if now.weekday() >= 5 or not (dt.time(6) <= now.time() < dt.time(17)):
        return
    lv = lv if lv is not None else data.gold_levels()
    if not lv or lv.get("error") or not lv.get("gc_spot"):
        return
    cur = {k: lv.get(k) for k in LEVEL_KEYS if lv.get(k)}
    last = json.loads(LEVELS_FILE.read_text()) if LEVELS_FILE.exists() else None
    if last and any(abs(v / lv["gc_spot"] - 1) > 0.15 for v in last.values() if v):
        last = None              # the saved walls were junk (2026-12-02: 6312 with gold at 3655): start again quietly
    if not last:
        LEVELS_FILE.parent.mkdir(exist_ok=True)
        LEVELS_FILE.write_text(json.dumps(cur))
        return
    tol = lv["gc_spot"] * 0.003
    moved = [(k, last[k], v) for k, v in cur.items() if k in last and abs(v - last[k]) >= tol]
    if moved and store.add_alert(f"levels:{now.date().isoformat()}", "levels", "TradingView levels changed",
                                 " · ".join(f"{LEVEL_KEYS[k]} {a:,.0f} → {b:,.0f}" for k, a, b in moved)
                                 + ". Copy a fresh script (Levels tab) to update your chart."):
        LEVELS_FILE.write_text(json.dumps(cur))


def release_alerts(now: dt.datetime, events: list[dict] | None = None):
    """Heads-up up to 20 minutes before a high-impact US release, with the call it lands in."""
    events = events if events is not None else data.calendar()
    for e in events:
        t = dt.datetime.fromisoformat(e["time"])
        if e.get("impact") != "High" or not (dt.timedelta(0) < t - now <= dt.timedelta(minutes=20)):
            continue
        live = next((c for c in (store.latest(k) for k in ("ny", "asia", "overnight")) if c
                     and dt.datetime.fromisoformat(c["start"]) - dt.timedelta(hours=1) <= t < dt.datetime.fromisoformat(c["end"])), None)
        call = (f" {store.LABELS[live['kind']]} call: {live['lean'].upper()}"
                + (", range widened for it." if (live["payload"].get("range") or {}).get("widened_for") else ".")) if live else ""
        fx = " · ".join(x for x in (f"forecast {e['forecast']}" if e.get("forecast") else "",
                                    f"previous {e['previous']}" if e.get("previous") else "") if x)
        store.add_alert(f"release:{e['title']}:{e['time']}", "release", f"{e['title']} at {usertime.at(t)}",
                        (fx + "." if fx else "") + " Moves on data days have been about 45% bigger." + call)


def touch_alerts(now: dt.datetime, bars=None):
    """During the NY session: price reached the call or put wall. Labelled untested; the forward test counts it."""
    c = store.latest("ny")
    if not c or c.get("result"):
        return
    start, end = dt.datetime.fromisoformat(c["start"]), dt.datetime.fromisoformat(c["end"])
    lv = c["payload"].get("levels") or {}
    if not (start <= now < end) or lv.get("error"):
        return
    bars = bars if bars is not None else data.session_bars("GC=F", start, now + dt.timedelta(minutes=1))
    if bars is None or not len(bars):
        return
    ref = float(bars["Open"].iloc[0])
    hi, lo, last = float(bars["High"].max()), float(bars["Low"].min()), float(bars["Close"].iloc[-1])
    tol = ref * levels_test.TOUCH
    for key, name in (("call_wall", "call wall"), ("put_wall", "put wall")):
        w = lv.get(key)
        if not w:
            continue
        hit = hi >= w - tol if w > ref else lo <= w + tol
        if hit:
            store.add_alert(f"touch:{c['id']}:{key}", "touch", f"Gold reached the {name} {w:,.0f}",
                            f"Now {last:,.1f}. This level is untested: the app is checking whether walls hold better than "
                            f"ordinary prices (Record → Research). Not a signal on its own.")


CHECKPOINTS = (  # (key, title, what to decide) — mirrors ROADMAP.md
    ("live15", "Live record now judged", "Live accuracy is now compared with the backtest (on track / below / above)."),
    ("live50", "First real look at the live record", "Is live accuracy wildly off the backtest? If clearly below, consider pausing this call type."),
    ("live100", "Model review point", "The only point where a v2 of this model may be proposed (RESEARCH_METHODOLOGY.md §9)."),
)


def checkpoint_alerts():
    """One alert when each pre-set review point is reached, so results are looked at on schedule (ROADMAP.md)."""
    for kind, s in store.live_vs_tested(engine.MODEL_STATS).items():
        for n, (key, title, what) in zip((15, 50, 100), CHECKPOINTS):
            if s["n"] >= n:
                store.add_alert(f"checkpoint:{key}:{kind}", "checkpoint", f"Checkpoint: {title} ({store.LABELS[kind]})",
                                f"{s['n']} graded calls: live {round(s['hit'] * 100)}% vs backtest "
                                f"{round((s['tested'] or 0) * 100)}% (in-sample). {what}")
    r = store.research_status()
    for key, title, block in (("walls", "Options walls", r.get("walls")), ("news", "News factor", r.get("news")),
                              ("datadays", "Big data days", r.get("red_folder"))):
        if block and block.get("collected", 0) >= block.get("needed", 30):
            store.add_alert(f"checkpoint:{key}", "checkpoint", f"Checkpoint: {title} ready to review",
                            f"{block['collected']} cases collected. The result is in Record → Research in progress; "
                            f"see ROADMAP.md for the decision it unlocks.")
    sun = store.sunday_evening_count()
    if sun >= 20:
        store.add_alert("checkpoint:sunday", "checkpoint", "Checkpoint: Sunday evenings",
                        f"{sun} live Sunday-evening calls graded. Decide whether to keep calling Sunday evenings or go "
                        f"neutral on them in a v2 (the backtest showed no edge).")
    rl = store.range_stats().get("all", {})
    if rl.get("n", 0) >= 50:
        store.add_alert("checkpoint:range", "checkpoint", "Checkpoint: expected range",
                        f"Live coverage {round(rl['rate'] * 100)}% over {rl['n']} sessions (target 70%).")


USER_NOTES: dict | None = None      # set by cloud_run from your encrypted notes; the local server reads notes.json


def user_notes() -> dict:
    import json
    if USER_NOTES is not None:
        return USER_NOTES
    return json.loads(NOTES_FILE.read_text()) if NOTES_FILE.exists() else {}


def price_alerts(now: dt.datetime, bars=None):
    """Your own price alerts ('tell me when gold reaches 3,700'). Uses the highs and lows of every 15-minute bar
    since the alert was set, so a spike between two runs isn't missed. Each alert fires once."""
    import usernotes
    alerts = usernotes.price_alerts(user_notes())
    if not alerts:
        return
    bars = bars if bars is not None else data.history("GC=F", "5d", "15m", ttl=120)
    if bars is None or not len(bars):
        return
    last = float(bars["Close"].iloc[-1])
    for a in alerts:
        since = bars[bars.index >= dt.datetime.fromisoformat(a["created"].replace("Z", "+00:00"))]
        if not len(since):
            continue
        hit = float(since["High"].max()) >= a["price"] if a["dir"] == "above" else float(since["Low"].min()) <= a["price"]
        if hit:
            store.add_alert(f"price:{a['id']}", "price", f"Gold reached {a['price']:,.1f} (your alert)",
                            f"Now {last:,.1f}." + (f" Your note: {a['note']}" if a["note"] else ""))


def price_alert_status() -> dict:
    """{alert id: time it fired} for the app's list of your alerts."""
    return {a["key"][6:]: a["at"] for a in store.alerts(200) if a["key"].startswith("price:")}


def monthly_report(now: dt.datetime):
    """On the 1st (from 09:30 ET): the past month, the live record so far, research progress and the next
    checkpoints, in one notification."""
    if now.day != 1 or now.time() < dt.time(9, 30):
        return
    last = now.date() - dt.timedelta(days=1)
    first = last.replace(day=1)
    m = store.week_summary(first, last)                    # works for any date range
    short = {"ny": "NY", "overnight": "Overnight", "asia": "Asia", "sunday": "Sunday"}
    pc = lambda w, n: f"{w}/{n} ({round(w / n * 100)}%)" if n else "0"
    lines = []
    if m and m["n"]:
        lines.append(f"{first:%B}: {pc(m['win'], m['n'])} directional calls right · "
                     + " · ".join(f"{short[k]} {w}/{n}" for k, (w, n) in m["per"].items())
                     + (f" · {m['flat']} flat" if m["flat"] else ""))
        if m["range_n"]:
            lines.append(f"Range held {m['range_inside']} of {m['range_n']} sessions (target about 70%).")
    else:
        lines.append(f"{first:%B}: no graded directional calls.")
    tested = store.live_vs_tested(engine.MODEL_STATS)
    lines.append("So far: " + " · ".join(
        f"{short[k]} {round(s['hit'] * 100)}% of {s['n']} vs backtest {round((s['tested'] or 0) * 100)}%"
        if s["n"] else f"{short[k]} 0 calls" for k, s in tested.items()))
    r = store.research_status()
    lines.append(f"Research: walls {r['walls']['collected']}/{r['walls']['needed']} touches · "
                 f"news {min(r['news']['collected'], r['news']['needed'])}/{r['news']['needed']} · "
                 f"data days {min(r['red_folder']['collected'], r['red_folder']['needed'])}/{r['red_folder']['needed']}")
    nxt = sorted((15 - s["n"], short[k]) for k, s in tested.items() if s["n"] < 15)
    if nxt:
        lines.append(f"Next checkpoint: {nxt[0][1]} live record judged in {nxt[0][0]} more graded calls.")
    lines.append("Backtest rates are in-sample; small samples are mostly noise.")
    store.add_alert(f"monthly:{first:%Y-%m}", "report", f"Monthly report: {first:%B %Y}", "\n".join(lines))


def weekly_recap(now: dt.datetime):
    """Sunday from 09:30 ET: one alert summing up the past week's graded calls (Sunday to Saturday)."""
    if now.weekday() != 6 or now.time() < dt.time(9, 30):
        return
    first, last = now.date() - dt.timedelta(days=7), now.date() - dt.timedelta(days=1)
    s = store.week_summary(first, last)
    if not s:
        return
    pc = f" ({round(s['win'] / s['n'] * 100)}%)" if s["n"] else ""
    short = {"ny": "NY", "overnight": "Overnight", "asia": "Asia", "sunday": "Sunday"}
    parts = [f"{short[k]} {w}/{n}" for k, (w, n) in s["per"].items()]
    body = (" · ".join(parts) + (f" · {s['flat']} flat" if s["flat"] else "") + "."
            + (f" Neutral calls: {s['neutral_win']} of {s['neutral_n']} right (scored separately)." if s["neutral_n"] else "")
            + (f" Range held {s['range_inside']} of {s['range_n']} sessions." if s["range_n"] else "")
            + (f" Small sample: {s['n']} directional calls is mostly noise." if 0 < s["n"] < 30 else ""))
    title = (f"Week recap: {s['win']} of {s['n']} directional calls right{pc}" if s["n"]
             else "Week recap: no directional calls graded")
    store.add_alert(f"weekly:{now.date().isoformat()}", "result", title, body)


def tick():
    try:
        usertime.configure(user_notes())        # your time zone, for times written into notifications
    except Exception:
        pass
    now = now_et()
    wd, t, d = now.weekday(), now.time(), now.date()
    due, has = engine.due_time, sessions.has_session         # has_session knows weekends and exchange holidays
    if has("ny", d) and engine.DUE["ny"] <= t < dt.time(17):   # 07:35 leaves room for GitHub's schedule delays
        ensure("ny", d, due("ny", d))
    if t >= engine.DUE["overnight"]:
        if has("overnight", d):
            ensure("overnight", d, due("overnight", d))
        if has("asia", d):
            ensure("asia", d, due("asia", d))
    if t < dt.time(8):
        prev = d - dt.timedelta(days=1)
        if has("overnight", prev):
            ensure("overnight", prev, due("overnight", prev))
        if t < dt.time(2) and has("asia", prev):      # catch-up only while the Asia window is still open
            ensure("asia", prev, due("asia", prev))
    # Sunday gap: a 10:00 preview, remade at 17:15 when the gold tokens have priced most of the weekend.
    if has("sunday", d) and dt.time(10) <= t < dt.time(18):
        ensure("sunday", d, due("sunday", d))
    holiday_alerts(now)
    n = store.grade_pending()
    if n:
        log(f"graded {n} call(s)")
    health_alerts()
    weekly_recap(now)
    for name, fn in (("monthly report", lambda: monthly_report(now)), ("price alerts", lambda: price_alerts(now)),
                     ("range check", lambda: range_alerts(now)), ("levels check", lambda: levels_alert(now)),
                     ("release check", lambda: release_alerts(now)), ("wall check", lambda: touch_alerts(now)),
                     ("checkpoints", checkpoint_alerts), ("price cross-check", lambda: price_crosscheck(now))):
        try:
            fn()
            pipeline_ok(name)
        except Exception as e:                  # a data hiccup must never break the run
            pipeline_error(name, e)
            log(f"{name} failed: {e}")


def scheduler():
    while True:
        try:
            tick()
        except Exception:
            log(f"scheduler error:\n{traceback.format_exc(limit=3)}")
        time.sleep(60)


# ---------------------------------------------------------------- live read + state

def live_read() -> dict:
    def build():
        now = now_et()
        snap, levels = data.snapshot(), data.gold_levels()
        news = ai.score_news(data.headlines(), upcoming_events())
        votes = engine.macro_votes(snap, levels) + engine.session_votes("now", now)
        gd = engine.gold_day_vote(snap)
        if gd:
            votes.append(gd)
        nv = engine.news_vote(news["news_score"], news.get("themes", ""))
        if nv:
            votes.append(nv)
        votes = engine.apply_profile(votes, "now", now)
        return {"combined": engine.rate(engine.combine(votes), "now", now), "votes": votes, "at": now.isoformat(),
                "profile": engine.profile_for("now", now)}
    return data.cached("live", 90, build)


def news_view() -> dict:
    news = ai.score_news(data.headlines(), upcoming_events())
    items = news.get("items") or data.headlines()
    takes = {t["index"]: t for t in news.get("headline_takes", []) if news.get("source") == "ai"}
    out = []
    for i, h in enumerate(items):
        t = takes.get(i)
        out.append({**h, "lean": t["lean"] if t else None, "why": t["why"] if t else None, "key": bool(t)})
    previews = {}
    for p in news.get("event_previews", []):
        evs = news.get("events") or []
        if 0 <= p["index"] < len(evs):
            e = evs[p["index"]]
            previews[(e["title"], e["time"])] = p
    return {"themes": news.get("themes"), "score": news.get("news_score"), "source": news.get("source"),
            "provider": news.get("provider"),
            "items": out, "previews": previews}


@app.get("/api/briefs")
def briefs_api():
    return store.briefs()


@app.get("/api/export")
def export_api():
    return store.export_rows()


NOTES_FILE = ROOT / "data" / "notes.json"      # local server only; the phone and web page keep notes on the worker


@app.get("/api/notes")
def notes_get():
    import json
    return json.loads(NOTES_FILE.read_text()) if NOTES_FILE.exists() else {}


@app.post("/api/notes")
async def notes_post(request: Request):
    import json
    notes = await request.json()
    if not isinstance(notes, dict):
        raise HTTPException(400)
    NOTES_FILE.parent.mkdir(exist_ok=True)
    NOTES_FILE.write_text(json.dumps(notes))
    return {"ok": True}


@app.get("/api/state")
def state():
    now = now_et()
    snap = data.snapshot()
    nv = news_view()
    events = []
    for e in data.calendar():
        p = nv["previews"].get((e["title"], e["time"]))
        events.append({**e, "lean": p["lean"] if p else None, "why": p["why"] if p else None,
                       "past": dt.datetime.fromisoformat(e["time"]) < now})
    sess = engine.current_session(now)
    sess.pop("start", None)
    calls = {k: store.latest(k) for k in ("ny", "overnight", "asia", "sunday")}
    return {
        "now": now.isoformat(),
        "session": sess,
        "markets": {k: v for k, v in snap.items() if "last" in v},
        "series": data.intraday_series(),
        "calls": calls,
        # Re-runs made after the official call: shown beside it, never graded.
        "reruns": {k: r for k in calls if calls[k] and (r := store.latest_rerun(k))
                   and r["day"] == calls[k]["day"]
                   and dt.datetime.fromisoformat(r["created"]) > dt.datetime.fromisoformat(calls[k]["created"])},
        "model_version": {"version": engine.MODEL_VERSION, "frozen_on": engine.MODEL_FROZEN_ON,
                          "fingerprint": engine.model_fingerprint(),
                          "frozen": engine.model_fingerprint() == engine.MODEL_FINGERPRINT,
                          "grading": store.GRADING},
        "live": live_read(),
        "levels": data.gold_levels(),
        "positioning": data.positioning(),
        "real10": snap.get("real10"),
        "events": events,
        "news": {k: v for k, v in nv.items() if k != "previews"},
        "history": store.history(),
        "stats": store.stats(),
        "model": engine.MODEL_STATS,
        "live_vs_tested": store.live_vs_tested(engine.MODEL_STATS),
        "research": store.research_status(),
        "ranges_live": store.range_stats(),
        "pipeline": dict(PIPE, data=data_health(snap)),
        "upcoming": upcoming_calls(now),
        "holidays": trading_calendar.upcoming(now.date()),
        "quiet_slots": quiet_slots(now),
        "price_alerts_hit": price_alert_status(),
        "alerts": store.alerts(),
        "ai": ai.status(),
        "log": log_lines[-12:],
    }


def target_day(kind: str) -> dt.date:
    now = now_et()
    d = now.date()
    if kind == "ny":
        if now.weekday() >= 5:
            d += dt.timedelta(days=7 - now.weekday())     # weekend -> next Monday
        elif now.time() >= dt.time(17):
            d += dt.timedelta(days=3 if now.weekday() == 4 else 1)
    elif kind in ("overnight", "asia"):
        if now.time() < dt.time(2 if kind == "asia" else 8) and now.weekday() < 5:
            d -= dt.timedelta(days=1)
        if d.weekday() in (4, 5):
            d += dt.timedelta(days=6 - d.weekday())        # Fri/Sat evening -> Sunday evening
    elif kind == "sunday":
        d += dt.timedelta(days=(6 - now.weekday()) % 7)
    return d


@app.post("/api/run/{kind}")
def run(kind: str):
    if kind not in ("ny", "overnight", "asia", "sunday"):
        raise HTTPException(404)
    day = target_day(kind)
    call = make_call(kind, day, replace=True, trigger="manual")
    data._cache.pop("live", None)
    return {"ok": True, "day": day.isoformat(), "lean": call["lean"], "status": call["status"]}


@app.post("/api/refresh-news")
def refresh_news():
    data._cache.pop(("news", None), None)
    data._cache.pop("live", None)
    n = ai.score_news(data.headlines(), upcoming_events(), force=True)
    return {"ok": True, "source": n.get("source"), "provider": n.get("provider"), "error": ai.status()["last_error"]}


@app.get("/api/pine", response_class=PlainTextResponse)
def pine():
    lv = data.gold_levels()
    if lv.get("error"):
        # No options levels right now: still give a script (sessions, calls, the tested range), saying why.
        spot = lv.get("gc_spot") or (data.snapshot().get("gold") or {}).get("last")
        if not spot:
            raise HTTPException(503, lv["error"])
        lv = {"gc_spot": round(spot, 1), "unavailable": lv["error"]}
    now = now_et()
    return pine_script(lv, now, focus_range(), pine_calls(now))


def focus_range() -> tuple[str, dict] | None:
    """The tested expected range of the session in focus (live, else next): (label, range)."""
    now, best = now_et(), None
    for k in ("ny", "asia", "overnight"):
        c = store.latest(k)
        if not c or not c["payload"].get("range") or dt.datetime.fromisoformat(c["end"]) <= now:
            continue
        key = (dt.datetime.fromisoformat(c["start"]) > now, dt.datetime.fromisoformat(c["end"]))   # live first
        if best is None or key < best[0]:
            best = (key, c)
    return (store.LABELS[best[1]["kind"]], best[1]["payload"]["range"]) if best else None


def pine_calls(now: dt.datetime) -> list[dict]:
    """The calls the TradingView corner box shows: the latest of each kind, unless its session ended more than
    12 hours ago. Only what the call already says (lean, conviction, backtest record); nothing new."""
    out = []
    for k in ("ny", "overnight", "asia", "sunday"):
        c = store.latest(k)
        if not c:
            continue
        start, end = dt.datetime.fromisoformat(c["start"]), dt.datetime.fromisoformat(c["end"])
        if end <= now - dt.timedelta(hours=12):
            continue
        comb = c["payload"].get("combined") or {"lean": c["lean"]}
        label, record = brief.conviction(comb, engine.MODEL_STATS)
        meta = c["payload"].get("meta") or {}
        note = (" · preview, remade at " + dt.datetime.fromisoformat(meta["due"]).strftime("%H:%M") + " ET"
                if meta.get("official") is False and meta.get("due") else
                " · delayed" if meta.get("delayed") else "")
        out.append({"kind": k, "label": store.LABELS.get(k, k), "lean": c["lean"],
                    "text": f"{label} · {record}{note}", "start": start, "end": end,
                    # grading rule v1: from the later of session start and call time (Sunday: from Friday's close)
                    "ref": start if k == "sunday" else max(start, dt.datetime.fromisoformat(c["created"]))})
    return sorted(out, key=lambda x: x["start"])


PINE_COLORS = {"call": "color.teal", "put": "color.red", "flip": "color.orange", "pain": "color.gray",
               "em": "color.new(color.blue, 30)", "rng": "color.new(color.yellow, 10)"}


def _pine_str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', "'") + '"'


def _ms(t: dt.datetime) -> int:
    return int(t.timestamp() * 1000)


def pine_script(lv: dict, now: dt.datetime, rng: tuple[str, dict] | None = None,
                calls: list[dict] | None = None) -> str:
    """TradingView Pine v6 script with the app's levels.

    - One on/off switch per group (Inputs -> Show) controls its line, right-edge label and price-scale tag
      together (TradingView's own Style checkboxes don't reach lines or labels).
    - Lines start when the levels were made, rather than being painted across past bars as if they existed then.
    - The levels are gold futures prices. On any other gold chart (spot XAUUSD, another contract) the script
      measures the chart's price at the moment the levels were made, on 15-minute bars, and shifts every level by
      the gap. A chart that isn't gold at all gets a warning instead of misplaced lines.
    - Untested levels (walls, flip, max pain, options expected move) are dashed; the tested session range is solid.
    - Session shading, each session's opening price (what calls are graded from) and the +-0.1% flat zone are
      worked out by TradingView from the chart itself, so they keep updating after the levels go stale.
    - The corner box shows the app's current calls and how the chart has moved since each session's open.
    The levels are fixed numbers: TradingView scripts can't fetch outside data, so the corner box turns red after
    24 h as a reminder to copy a fresh script from the app."""
    stamp = now.strftime("%Y-%m-%d %H:%M ET")
    em, spot = lv.get("expected_move") or 0, lv["gc_spot"]
    calls = calls or []
    # (variable, name shown, value, colour, group switch, tested)
    levels = [("callW", "Call wall", lv.get("call_wall"), "call", "showWalls", False),
              ("putW", "Put wall", lv.get("put_wall"), "put", "showWalls", False),
              ("flip", "Gamma flip", lv.get("gamma_flip"), "flip", "showFlip", False),
              ("pain", "Max pain", lv.get("max_pain"), "pain", "showPain", False),
              ("emHi", "EM high", round(spot + em, 1) if em else None, "em", "showEM", False),
              ("emLo", "EM low", round(spot - em, 1) if em else None, "em", "showEM", False)]
    if rng:
        name, r = rng
        levels += [("rngHi", f"{name} range high", r["hi"], "rng", "showRange", True),
                   ("rngLo", f"{name} range low", r["lo"], "rng", "showRange", True)]
    levels = [x for x in levels if x[2]]
    out = [
        "//@version=6",
        f"// Gold Bias levels, generated {stamp}. Walls, flip, max pain and expected move (EM) come from delayed GLD",
        "// options converted to gold futures prices; they are untested (the app is testing them) and drawn dashed.",
        "// The session range is the app's tested expected range (about 7 in 10 sessions closed inside it in testing).",
        "// Works on GC1!, MGC1! and spot gold (XAUUSD): levels are shifted by the gap between the chart and gold",
        "// futures when they were made. Fixed numbers: they do not update. Copy a fresh script from the app each day.",
        "// Sessions (shading, opening price, flat zone) are worked out from the chart and keep updating.",
        'indicator("Gold Bias levels", overlay=true, max_lines_count=40, max_labels_count=20, max_boxes_count=12)',
        "",
        f'gen = timestamp("America/New_York", {now.year}, {now.month}, {now.day}, {now.hour}, {now.minute})',
        f"REF = {spot}    // the app's gold futures price when the levels were made",
        'showWalls = input.bool(true, "Call / put walls", group="Show")',
        'showFlip = input.bool(true, "Gamma flip", group="Show")',
        'showPain = input.bool(true, "Max pain", group="Show")',
        'showEM = input.bool(false, "Expected move (GLD options)", group="Show")',
    ]
    if rng:
        out.append('showRange = input.bool(true, "Session range (tested)", group="Show")')
    out += [
        'showSess = input.bool(true, "Sessions: shading, opening price, flat zone", group="Show")',
        'showText = input.bool(true, "Labels at the right edge", group="Show")',
        'showInfo = input.bool(true, "Corner box (age, calls)", group="Show")',
        'basis = input.string("Auto", "Match this chart\'s price", options=["Auto", "Off", "Manual"], group="Chart", '
        'tooltip="The levels are gold futures prices. Auto measures the gap between this chart and gold futures when '
        'the levels were made (spot gold such as XAUUSD is usually some tens of dollars below futures) and shifts every '
        'level by it. Off: no shift. Manual: use the number below.")',
        'manualShift = input.float(0.0, "Manual shift (added to every level)", group="Chart")',
        "",
        '// To hide something: indicator settings -> Inputs -> "Show". (Style tab checkboxes can\'t reach lines.)',
        "",
        "// Price of this chart when the levels were made, measured on 15-minute bars whatever the chart's timeframe",
        "// (inside a bar: interpolated; during a market closure: the last price before it).",
        "priceAt(int t) =>",
        "    var float p = na",
        "    if time <= t",
        "        p := na(time_close) or t >= time_close ? close : open + (close - open) * (t - time) / (time_close - time)",
        "    p",
        'refPx = request.security(syminfo.tickerid, "15", priceAt(gen))',
        "isGold = na(refPx) ? math.abs(close / REF - 1) < 0.1 : math.abs(refPx / REF - 1) < 0.1",
        'shift = basis == "Off" ? 0.0 : basis == "Manual" ? manualShift : na(refPx) ? 0.0 : refPx - REF',
        'showLv = isGold or basis != "Auto"',
        "",
        # Lines start at the first bar at/after the time the levels were made. (Anchoring them to that time
        # directly failed when it fell in a market closure: both ends landed on one point, drawn vertically.)
        "var int genBar = na",
        "if na(genBar) and time >= gen",
        "    genBar := bar_index",
        "startBar = na(genBar) ? bar_index : genBar",
        "",
        "pctFrom(float lvl) =>",
        "    d = (lvl - close) / close * 100",
        '    (d >= 0 ? "+" : "") + str.tostring(d, "0.0") + "%"',
        ""]
    color_of = {}
    for var, name, value, col, sw, tested in levels:
        c = PINE_COLORS[col]
        c = c if c.startswith("color.new") else f"color.new({c}, 0)"
        color_of[var] = c
        style = "line.style_solid" if tested else "line.style_dashed"
        out += [
            f'{var} = input.float({value}, "{name}", group="Levels (from the app, gold futures prices)")',
            f"{var}S = {var} + shift",
            f"var line {var}Ln = na",
            # editable=false: keep it out of the Style tab, whose checkbox would hide only this price tag and
            # not the line or label (drawings it can't reach). Inputs -> Show is the one switch for all three.
            f'plot({sw} and showLv ? {var}S : na, "{name}", {c}, display=display.price_scale, editable=false)',
            f"if barstate.islast and {sw} and showLv",
            f"    if na({var}Ln)",
            f"        {var}Ln := line.new(startBar, {var}S, startBar + 1, {var}S, xloc=xloc.bar_index, "
            f"extend=extend.right, color={c}, width=2, style={style})",
            "    else",
            f"        line.set_y1({var}Ln, {var}S)",
            f"        line.set_y2({var}Ln, {var}S)",
            ""]
    # Labels: levels within ~0.3% of each other share one stacked label, so their text doesn't overprint.
    tol = spot * 0.003
    clusters: list[list] = []
    for lvl in sorted(levels, key=lambda x: -x[2]):
        if clusters and clusters[-1][-1][2] - lvl[2] <= tol:
            clusters[-1].append(lvl)
        else:
            clusters.append([lvl])
    for i, cl in enumerate(clusters):
        tc = color_of[cl[0][0]] if len(cl) == 1 else "color.new(color.white, 15)"
        y = f"{cl[0][0]}S" if len(cl) == 1 else "(" + " + ".join(f"{x[0]}S" for x in cl) + f") / {len(cl)}"
        out += [f"var label lb{i} = na",
                "if barstate.islast",
                f"    label.delete(lb{i})",
                f'    t{i} = ""']
        for var, name, value, col, sw, tested in cl:
            out += [f"    if {sw}",
                    f'        t{i} += (t{i} == "" ? "" : "\\n") + "{name} " + str.tostring({var}S, "#.0") + '
                    f'" (" + pctFrom({var}S) + ")"']
        out += [f'    if showText and showLv and t{i} != ""',
                f"        lb{i} := label.new(bar_index + 2, {y}, t{i}, style=label.style_label_left, "
                f"color=color.new(color.black, 100), textcolor={tc}, size=size.small)",
                ""]

    # Sessions, worked out from the chart (ET clock times, as in sessions.py). Only on charts whose bars line up
    # with whole hours (1 to 60 minutes, dividing an hour), so a bar starts exactly at 08:00 and 18:00.
    out += [
        "canSess = showSess and timeframe.isintraday and timeframe.in_seconds() <= 3600 and "
        "3600 % timeframe.in_seconds() == 0",
        'inNY = not na(time(timeframe.period, "0800-1700:1234567", "America/New_York"))',
        'inON = not na(time(timeframe.period, "1800-0800:1234567", "America/New_York"))',
        'inAsia = not na(time(timeframe.period, "1800-0200:1234567", "America/New_York"))',
        # London (02:00-08:00) is the second half of the overnight session. Shown for orientation only: the app
        # makes no London call (9 candidates tested, none beat always-bullish in both halves; research/CANDIDATES.md).
        'inLon = not na(time(timeframe.period, "0200-0800:1234567", "America/New_York"))',
        "bgcolor(canSess and inNY ? color.new(color.blue, 93) : canSess and inAsia ? color.new(color.purple, 93) : "
        "canSess and inLon ? color.new(color.green, 94) : na, editable=false)",
        "// London's opening price, for orientation (no London call, so no flat zone).",
        "var line lLn = na",
        "if canSess",
        "    if inLon and not inLon[1]",
        "        lLn := line.new(bar_index, open, bar_index, open, color=color.new(color.green, 30), width=1, "
        "style=line.style_dotted)",
        '        label.new(bar_index, open, "London open " + str.tostring(open, "#.0") + " · no call", '
        "style=label.style_label_lower_left, color=color.new(color.black, 100), textcolor=color.new(color.green, 20), "
        "size=size.tiny)",
        "    else if inLon and not na(lLn)",
        "        line.set_x2(lLn, bar_index)",
        "// Each session's opening price (what the app grades calls from) and the +-0.1% flat zone around it:",
        "// a directional call that ends inside the zone counts as flat, neither right nor wrong.",
        "var line sLn = na",
        "var box sBx = na",
        "if canSess",
        "    if (inNY and not inNY[1]) or (inON and not inON[1])",
        '        nm = inNY ? "NY open " : "Overnight / Asia open "',
        "        sLn := line.new(bar_index, open, bar_index, open, color=color.new(color.white, 40), width=1, "
        "style=line.style_dotted)",
        "        sBx := box.new(bar_index, open * 1.001, bar_index, open * 0.999, border_color=color.new(color.gray, 100), "
        'bgcolor=color.new(color.gray, 82), text=nm + str.tostring(open, "#.0") + " · flat zone ±0.1%", '
        "text_size=size.tiny, text_color=color.new(color.gray, 20), text_halign=text.align_left, "
        "text_valign=text.align_top)",
        "    else if (inNY or inON) and not na(sLn)",
        "        line.set_x2(sLn, bar_index)",
        "        box.set_right(sBx, bar_index)",
        ""]

    # The corner box: age and shift, then the app's calls with how this chart has moved since each session's
    # reference price (grading rule v1: open of the first bar at/after the later of session start and call time).
    out += [
        "// Chart move from a session's reference price to its end (or to now while it is live), on 15-minute bars.",
        "moveSince(int ref, int stop) =>",
        "    var float o = na",
        "    var float l = na",
        "    if time >= ref and time < stop",
        "        if na(o)",
        "            o := open",
        "        l := close",
        "    [o, l]",
        "",
        "callRow(string name, string lean, int dir, string rec, int s, int e, float o, float l, bool track) =>",
        "    m = na(o) or na(l) ? na : (l - o) / o * 100",
        '    mt = na(m) ? "" : (m >= 0 ? "+" : "") + str.tostring(m, "0.00") + "%"',
        '    string status = "live"',
        "    if timenow < s",
        '        status := "starts " + str.format_time(s, "EEE HH:mm", "America/New_York") + " ET"',
        "    else if timenow >= e",
        '        status := track and mt != "" ? "ended, " + mt + " on this chart (the app grades it)" : "ended"',
        '    else if track and mt != ""',
        '        v = dir == 0 ? (math.abs(m) < 0.4 ? "inside ±0.4%" : "outside ±0.4%") : math.abs(m) < 0.1 ? "flat" : '
        '(m > 0) == (dir > 0) ? "going its way" : "going against it"',
        '        status := "so far " + mt + ": " + v',
        '    txt = name + ": " + lean + " · " + rec + " · " + status',
        "    col = timenow >= e ? color.new(color.gray, 20) : dir > 0 ? color.teal : dir < 0 ? color.red : color.silver",
        "    [txt, col]",
        ""]
    arrows = {"bullish": "BULLISH ↗", "bearish": "BEARISH ↘", "neutral": "NEUTRAL →"}
    for i, c in enumerate(calls):
        out += [f"c{i}S = {_ms(c['start'])}    // {c['label']} session {c['start']:%a %H:%M} ET",
                f"c{i}E = {_ms(c['end'])}    // ends {c['end']:%a %H:%M} ET",
                f'[c{i}o, c{i}l] = request.security(syminfo.tickerid, "15", moveSince({_ms(c["ref"])}, c{i}E))']
    rows = 2 + len(calls)
    out += [
        "",
        f"var table info = table.new(position.top_right, 1, {rows})",
        "if barstate.islast and showInfo",
        "    hrs = (timenow - gen) / 3600000.0",
        "    stale = hrs > 24",
        '    sh = basis == "Off" or math.abs(shift) < 0.5 ? "" : " · levels shifted " + (shift > 0 ? "+" : "") + '
        'str.tostring(shift, "0.0") + " to this chart"',
        '    txt = stale ? "Gold Bias levels are " + str.tostring(math.round(hrs / 24, 1)) + " days old: copy a fresh script" '
        f': "Gold Bias levels from {stamp}" + sh'
        + (' + " · no options levels: GLD open interest was missing, copy again after the US open"'
           if lv.get("unavailable") else ""),
        "    table.cell(info, 0, 0, txt, text_color=color.white, text_size=size.small, text_halign=text.align_left, "
        "bgcolor=stale ? color.new(color.red, 20) : color.new(color.gray, 70))"]
    for i, c in enumerate(calls):
        d = {"bullish": 1, "bearish": -1}.get(c["lean"], 0)
        out += [f"    [r{i}, k{i}] = callRow({_pine_str(c['label'])}, {_pine_str(arrows.get(c['lean'], c['lean']))}, {d}, "
                f"{_pine_str(c['text'])}, c{i}S, c{i}E, c{i}o, c{i}l, {'false' if c['kind'] == 'sunday' else 'true'})",
                f"    table.cell(info, 0, {i + 1}, r{i}, text_color={'k' + str(i)}, text_size=size.small, "
                "text_halign=text.align_left, bgcolor=color.new(color.black, 40))"]
    out += [
        "    if not showLv",
        f'        table.cell(info, 0, {rows - 1}, "These levels are gold prices and this chart isn\'t gold: use GC1!, '
        'MGC1! or XAUUSD (or set Inputs -> Chart to Manual)", text_color=color.white, text_size=size.small, '
        "text_halign=text.align_left, bgcolor=color.new(color.red, 20))",
        ""]
    return "\n".join(out)


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html")


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8077, log_level="warning")
