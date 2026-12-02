"""One scheduled run on GitHub Actions (every 15 minutes; see .github/workflows/gold-bias.yml).

1. Restores the app's data (call log, caches, last AI news read) from the previous run's encrypted copy.
2. Makes any call that is due (or the one asked for), grades finished calls, refreshes the live read.
3. Writes the phone site: the page, plus state.enc and data.enc encrypted with APP_PASSWORD.

    python cloud_run.py --task auto --prev site --out publish --repo owner/name
"""
from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).parent
DATA = ROOT / "data"


def upload_state(url: str, blob: str, pw: str):
    """Send the encrypted state to the Cloudflare trigger (signed with the key derived from the app
    password, the same one the Run buttons use). The app reads it from there at once; GitHub Pages
    stays the fallback, so a failure here only costs speed."""
    import hashlib
    import hmac
    import time
    import requests
    run_key = hashlib.sha256(("gold-bias-run:" + pw).encode()).hexdigest().encode()
    ts = int(time.time() * 1000)
    body = blob.encode()
    sig = hmac.new(run_key, f"state|{ts}|{hashlib.sha256(body).hexdigest()}".encode(), hashlib.sha256).hexdigest()
    try:
        r = requests.post(url, data=body, headers={"X-GB-TS": str(ts), "X-GB-SIG": sig}, timeout=20)
        print(f"uploaded state to Cloudflare: {r.status_code} {r.text.strip()[:80]}")
    except requests.RequestException as e:
        print(f"Cloudflare upload failed ({type(e).__name__}); the app will use GitHub Pages")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", default="auto", choices=["auto", "ny", "overnight", "asia", "sunday", "news"])
    ap.add_argument("--prev", default="site", help="folder holding the last published site (may be missing)")
    ap.add_argument("--out", default="publish", help="folder to write the new site into")
    ap.add_argument("--repo", default="", help="owner/name, for the Run-on-GitHub fallback")
    ap.add_argument("--run-url", default="", help="Cloudflare trigger /run URL for the in-app Run buttons")
    ap.add_argument("--state-url", default="", help="Cloudflare trigger /state URL: the encrypted data is uploaded "
                                                    "there too, so the app sees it without waiting for GitHub Pages")
    ap.add_argument("--phase", default="all", choices=["all", "fast", "ai"],
                    help="fast: make calls and publish without waiting on the AI; ai: then add the AI news read "
                         "and write-ups and publish again (nothing is published if there's nothing to add)")
    a = ap.parse_args()

    import ai
    import data
    import server
    import store
    import vault

    pw = server.app_password()
    if not pw:
        sys.exit("APP_PASSWORD is not set (add it as a GitHub secret).")

    # 1. restore
    prev = Path(a.prev)
    if (prev / "data.enc").exists():
        raw = vault.decrypt((prev / "data.enc").read_text(), pw)
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as t:
            t.extractall(ROOT, filter="data")
        print("restored previous data")
    news_file, log_file, pipe_file = DATA / "news_cache.json", DATA / "log.json", DATA / "pipeline.json"
    if news_file.exists():
        c = json.loads(news_file.read_text())
        ai._news_cache["news"] = (c["t"], c["news"])
    if log_file.exists():
        server.log_lines[:] = json.loads(log_file.read_text())[-100:]
    if pipe_file.exists():
        server.PIPE.update(json.loads(pipe_file.read_text()))
    started = data.now_et()
    server.PIPE.update(last_attempt_at=started.isoformat(), run_id=os.environ.get("GITHUB_RUN_ID"),
                       task=a.task, phase=a.phase)
    store.init()

    # Your notes and price alerts (encrypted on the worker): back them up, restore if lost, read the alerts.
    import usernotes
    notes_backup = None
    if a.state_url:
        prev_notes = (prev / "notes.enc").read_text() if (prev / "notes.enc").exists() else None
        notes_backup, what = usernotes.sync(usernotes.notes_url(a.state_url), prev_notes, pw)
        server.USER_NOTES = usernotes.decrypt(notes_backup, pw)
        server.PIPE["notes"] = {"status": what, "at": started.isoformat()}
        import usertime
        usertime.configure(server.USER_NOTES)           # manual runs don't go through tick()

    # 2. work
    server.AI_INLINE = a.phase == "all"
    if a.phase in ("all", "fast"):
        if a.task == "auto":
            server.tick()
        elif a.task == "news":
            if a.phase == "fast":
                print("news refresh happens in the AI phase")
                return
            r = ai.score_news(data.headlines(), server.upcoming_events(), force=True)
            server.log(f"news refreshed by {r.get('provider') or r.get('source')}")
            data._cache.pop("live", None)
        else:
            try:
                server.make_call(a.task, server.target_day(a.task), replace=True, trigger="manual")
            except Exception as e:                       # e.g. quality.InsufficientData: tell the app, still publish
                server.pipeline_error(f"{a.task} run", e)
                server.log(f"{a.task} run failed: {e}")
                store.add_alert(f"failed:manual:{a.task}:{started:%Y-%m-%dT%H:%M}", "problem",
                                f"{store.LABELS.get(a.task, a.task)} run failed", str(e)[:160])
            store.grade_pending()
    if a.phase == "ai":
        if not server.finish_writeups(refresh_news=a.task == "news"):
            print("nothing for the AI phase to add")
            return
    done = data.now_et()
    server.PIPE["last_run_ok_at" if a.phase != "ai" else "last_ai_at"] = done.isoformat()
    server.PIPE["last_run_seconds"] = round((done - started).total_seconds(), 1)
    calls = [c for c in (store.latest(k) for k in ("ny", "overnight", "asia", "sunday")) if c]
    if calls:
        server.PIPE["last_call_created_at"] = max(c["created"] for c in calls)
    st = server.state()
    try:
        st["pine"] = server.pine()
    except Exception:
        st["pine"] = None
    st["static"] = True

    # persist what the next run needs
    DATA.mkdir(exist_ok=True)
    hit = ai._news_cache.get("news")
    if hit:
        news_file.write_text(json.dumps({"t": hit[0], "news": hit[1]}, default=str))
    log_file.write_text(json.dumps(server.log_lines[-100:]))
    pipe_file.write_text(json.dumps(server.PIPE))

    # 3. publish
    out = Path(a.out)
    shutil.rmtree(out, ignore_errors=True)
    (out / "static").mkdir(parents=True)
    page = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
    flag = (f"<script>window.GB_STATIC=true;window.GB_REPO={json.dumps(a.repo)};"
            f"window.GB_RUN_URL={json.dumps(a.run_url)};window.GB_STATE_URL={json.dumps(a.state_url)};</script>")
    (out / "index.html").write_text(page.replace("<!--GB_STATIC-->", flag), encoding="utf-8")
    shutil.copy(ROOT / "static" / "manifest.webmanifest", out / "manifest.webmanifest")
    shutil.copy(ROOT / "static" / "sw.js", out / "sw.js")
    for icon in ("icon-192.png", "icon-512.png", "apple-touch-icon.png"):
        shutil.copy(ROOT / "static" / icon, out / "static" / icon)
    (out / ".nojekyll").write_text("")
    blob = vault.encrypt(json.dumps(st, default=str).encode(), pw)
    (out / "state.enc").write_text(blob)
    if a.state_url:
        upload_state(a.state_url, blob, pw)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        t.add(DATA, arcname="data")
    (out / "data.enc").write_text(vault.encrypt(buf.getvalue(), pw))
    # Past briefs, for the app's date picker (loaded only when you look back, so polling stays small).
    (out / "briefs.enc").write_text(vault.encrypt(json.dumps(store.briefs(), default=str).encode(), pw))
    # Every official call with its result, for the app's Export (a spreadsheet).
    (out / "export.enc").write_text(vault.encrypt(json.dumps(store.export_rows(), default=str).encode(), pw))
    if notes_backup:                                   # already encrypted by the app; copied as is
        (out / "notes.enc").write_text(notes_backup)
    # Run logs of a public repo are public: say that it worked, never what the calls are.
    print(f"published ({sum(1 for v in st['calls'].values() if v)} calls in the encrypted data)")


if __name__ == "__main__":
    main()
