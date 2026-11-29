"""Your encrypted notes blob: journal notes ("kind:day" -> {text, tag, at}) and your own price alerts
("__alerts__" -> [{id, price, dir, created, note}]).

The app encrypts it with the app password and keeps it on the trigger worker (/notes). Each cloud run:
  - backs it up: copies the encrypted blob, unchanged, next to the other published data (notes.enc), so the notes
    survive if the worker's copy is ever lost;
  - restores it: if the worker has no copy but the last backup does, puts the backup back on the worker;
  - reads your price alerts from it (server.price_alerts).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time

ALERTS_KEY = "__alerts__"


def notes_url(state_url: str) -> str:
    return state_url[: -len("/state")] + "/notes" if state_url.endswith("/state") else ""


def _sign(pw: str, text: str, ts: int) -> str:
    run_key = hashlib.sha256(("gold-bias-run:" + pw).encode()).hexdigest().encode()
    body = hashlib.sha256(text.encode()).hexdigest()
    return hmac.new(run_key, f"notes|{ts}|{body}".encode(), hashlib.sha256).hexdigest()


def fetch(url: str) -> tuple[int, str | None]:
    import requests
    try:
        r = requests.get(url, timeout=20)
        return r.status_code, (r.text if r.status_code == 200 else None)
    except requests.RequestException:
        return 0, None


def upload(url: str, text: str, pw: str) -> int:
    import requests
    ts = int(time.time() * 1000)
    try:
        return requests.post(url, data=text.encode(), timeout=20,
                             headers={"X-GB-TS": str(ts), "X-GB-SIG": _sign(pw, text, ts)}).status_code
    except requests.RequestException:
        return 0


def sync(url: str, previous_backup: str | None, pw: str, fetch_fn=fetch, upload_fn=upload) -> tuple[str | None, str]:
    """Returns (blob to publish as the backup, what happened)."""
    status, text = fetch_fn(url)
    if status == 200 and text:
        return text, "backed up"
    if status == 404 and previous_backup:
        code = upload_fn(url, previous_backup, pw)
        return previous_backup, f"worker copy missing: restored from backup ({code})"
    if previous_backup:
        return previous_backup, f"worker unreachable ({status}): kept the previous backup"
    return None, "no notes yet"


def decrypt(blob: str | None, pw: str) -> dict:
    if not blob:
        return {}
    import vault
    try:
        d = json.loads(vault.decrypt(blob, pw))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def price_alerts(notes: dict) -> list[dict]:
    out = []
    for a in notes.get(ALERTS_KEY) or []:
        try:
            out.append({"id": str(a["id"]), "price": float(a["price"]), "dir": "above" if a.get("dir") == "above" else "below",
                        "created": str(a["created"]), "note": str(a.get("note") or "")[:120]})
        except (KeyError, TypeError, ValueError):
            continue
    return out
