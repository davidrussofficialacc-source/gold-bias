"""An AI model scores the headlines, previews data releases and writes each call up.

Two providers, both configured only in this app's own .env:
  GEMINI_API_KEY     Google Gemini (free tier) - used first when present
  ANTHROPIC_API_KEY  Claude (paid, needs account credit)
Set AI_PROVIDER=claude or AI_PROVIDER=gemini to force one.

Without any key everything still works: news falls back to keyword scoring and the
write-up to a plain template.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

import anthropic
import requests
from dotenv import dotenv_values

ENV_FILE = Path(__file__).parent / ".env"
CLAUDE_DEFAULT = "claude-opus-5-5"
GEMINI_DEFAULT = "gemini-4-hydrogen"
GEMINI_FALLBACKS = ["gemini-3.8-flash", "gemini-3.6-flash"]
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GEMINI_BUDGET = int(os.environ.get("GEMINI_BUDGET", "150"))     # seconds per request, all retries included
BETAS = ["server-side-fallback-2026-07-01"]

_client = None
_last_error: str | None = None
_gemini_used: str | None = None
_news_cache: dict = {}
_lock = threading.Lock()


def _env() -> dict:
    """Read .env fresh each time, so a key pasted in later works without a restart."""
    return {k: (v or "").strip() for k, v in dotenv_values(ENV_FILE).items()}


def provider() -> str | None:
    env = _env()
    forced = env.get("AI_PROVIDER", "").lower()
    has = {"gemini": bool(env.get("GEMINI_API_KEY")), "claude": bool(env.get("ANTHROPIC_API_KEY"))}
    if forced in has:
        return forced if has[forced] else None
    if has["gemini"]:
        return "gemini"
    if has["claude"]:
        return "claude"
    return None


def model_name() -> str | None:
    p, env = provider(), _env()
    if p == "gemini":
        return _gemini_used or env.get("GEMINI_MODEL") or GEMINI_DEFAULT
    if p == "claude":
        return env.get("CLAUDE_MODEL") or CLAUDE_DEFAULT
    return None


def label() -> str:
    return {"gemini": "Gemini", "claude": "Claude"}.get(provider() or "", "AI")


def status() -> dict:
    p = provider()
    return {"provider": p, "label": label(), "model": model_name(), "enabled": p is not None,
            "last_error": _last_error}


def _get_client():
    """Only the key in this app's own .env is used, never one inherited from the shell."""
    global _client
    if _client is None:
        key = _env().get("ANTHROPIC_API_KEY")
        if not key:
            return None
        _client = anthropic.Anthropic(api_key=key, timeout=180.0)
    return _client


def _ask_json(system: str, prompt: str, schema: dict, effort: str = "medium") -> dict | None:
    """One structured-JSON request to whichever provider is set up. None on any failure."""
    p = provider()
    if p == "gemini":
        return _gemini_json(system, prompt, schema, think=effort)
    if p == "claude":
        return _claude_json(system, prompt, schema, effort)
    return None


def _parse_json_text(text: str) -> dict | None:
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1).strip()
    if not text.startswith("{"):
        i, j = text.find("{"), text.rfind("}")
        if i < 0 or j < 0:
            return None
        text = text[i:j + 1]
    try:
        out = json.loads(text)
        return out if isinstance(out, dict) else None
    except json.JSONDecodeError:
        return None


def _gemini_json(system: str, prompt: str, schema: dict, think: str | None = None) -> dict | None:
    """Gemini generateContent with JSON output. Tries the configured model, then free fallbacks.
    `think` sets the model's thinking level ("low" answers in seconds instead of minutes on these
    structured tasks); a model that rejects the setting is retried without it. If the server rejects
    the schema field, retries with the schema written into the prompt."""
    global _last_error, _gemini_used
    env = _env()
    headers = {"x-goog-api-key": env.get("GEMINI_API_KEY", ""), "Content-Type": "application/json"}
    models: list[str] = []
    for m in [env.get("GEMINI_MODEL") or GEMINI_DEFAULT] + GEMINI_FALLBACKS:
        if m not in models:
            models.append(m)
    # Time budget for the whole request, so a busy free tier can't hold a run up for minutes:
    # whatever didn't finish is retried by the next run.
    deadline = time.time() + GEMINI_BUDGET
    for model in models:
        attempts = [(m, t) for m in ("schema", "prompt") for t in ((think, None) if think else (None,))]
        for mode, level in attempts:
            left = deadline - time.time()
            if left < 8:
                _last_error = f"Gemini too slow right now (gave up after {GEMINI_BUDGET}s)"
                return None
            gen = {"responseMimeType": "application/json", "temperature": 0.3}
            if level:
                gen["thinkingConfig"] = {"thinkingLevel": level}
            text = prompt
            if mode == "schema":
                gen["responseJsonSchema"] = schema
            else:
                text += "\n\nReply with only a JSON object matching this JSON Schema:\n" + json.dumps(schema)
            body = {
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": text}]}],
                "generationConfig": gen,
            }
            try:
                r = requests.post(GEMINI_URL.format(model=model), headers=headers, json=body, timeout=min(150, left))
            except requests.Timeout:
                _last_error = f"Gemini {model} timed out"
                break                                     # try the next model with what's left
            except requests.RequestException:
                _last_error = "Could not reach the Gemini API"
                return None
            if r.status_code in (401, 403) or "API_KEY_INVALID" in r.text:
                _last_error = "Gemini key rejected - check GEMINI_API_KEY in .env"
                return None
            if r.status_code == 400 and (level or mode == "schema"):
                continue          # thinking level or schema field not accepted: try the next, simpler request
            if r.status_code != 200:
                try:
                    msg = r.json().get("error", {}).get("message", r.text)
                except ValueError:
                    msg = r.text
                _last_error = {404: f"Gemini model {model} not found",
                               429: f"Gemini free-tier limit reached on {model}"}.get(
                    r.status_code, f"Gemini error {r.status_code}: {msg[:160]}")
                break                                     # try the next model
            data = r.json()
            cands = data.get("candidates") or []
            if not cands:
                reason = (data.get("promptFeedback") or {}).get("blockReason", "no reply")
                _last_error = f"Gemini returned nothing ({reason})"
                break
            parts = (cands[0].get("content") or {}).get("parts") or []
            out = _parse_json_text("".join(p.get("text", "") for p in parts if not p.get("thought")))
            if out is None:
                _last_error = f"Could not read Gemini's reply ({cands[0].get('finishReason', '')})"
                continue
            _last_error, _gemini_used = None, model
            return out
    return None


def _claude_json(system: str, prompt: str, schema: dict, effort: str) -> dict | None:
    global _last_error
    client = _get_client()
    if client is None:
        return None
    try:
        resp = client.beta.messages.create(
            model=model_name(),
            max_tokens=12000,
            betas=BETAS,
            fallbacks="default",
            system=system,
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
            messages=[{"role": "user", "content": prompt}],
        )
        if resp.stop_reason == "refusal":
            _last_error = "Claude declined this request"
            return None
        if resp.stop_reason == "max_tokens":
            _last_error = "Claude's reply was cut off (max_tokens)"
            return None
        text = next((b.text for b in resp.content if b.type == "text"), None)
        if not text:
            _last_error = "Claude returned no text"
            return None
        _last_error = None
        return json.loads(text)
    except anthropic.AuthenticationError:
        _last_error = "Claude key rejected - check ANTHROPIC_API_KEY in .env"
    except anthropic.RateLimitError:
        _last_error = "Claude rate limit - will retry next run"
    except anthropic.APIStatusError as e:
        msg = str(e.message)
        _last_error = ("Claude account has no credit" if "credit balance" in msg
                       else f"Claude API error {e.status_code}: {msg[:160]}")
    except anthropic.APIConnectionError:
        _last_error = "Could not reach the Claude API"
    except (json.JSONDecodeError, StopIteration) as e:
        _last_error = f"Could not read Claude's reply: {e}"
    return None


# ---------------------------------------------------------------- news + event previews

SYSTEM_ANALYST = (
    "You are a gold (XAU/USD, COMEX GC futures) market analyst writing for one experienced discretionary "
    "trader. You judge how news is likely to move gold over the next trading session. Gold usually rises "
    "on a weaker dollar, falling real yields, dovish Fed expectations, geopolitical stress, central-bank "
    "buying and inflation fears, and falls on the opposite. Already-priced news matters less than "
    "surprises. Be direct and calibrated: neutral is a fine answer when the news is mixed or stale. "
    "Never give personalised financial advice or position sizing."
)

NEWS_SCHEMA = {
    "type": "object",
    "properties": {
        "news_score": {"type": "number", "description": "-1 (very bearish for gold) to +1 (very bullish)"},
        "themes": {"type": "string", "description": "One or two sentences on the dominant news themes."},
        "headline_takes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "lean": {"type": "string", "enum": ["bullish", "bearish", "neutral"]},
                    "why": {"type": "string"},
                },
                "required": ["index", "lean", "why"],
                "additionalProperties": False,
            },
        },
        "event_previews": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "lean": {"type": "string", "enum": ["bullish", "bearish", "neutral"]},
                    "why": {"type": "string"},
                },
                "required": ["index", "lean", "why"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["news_score", "themes", "headline_takes", "event_previews"],
    "additionalProperties": False,
}

BULL_WORDS = ("safe haven", "safe-haven", "rate cut", "dovish", "weaker dollar", "dollar slips", "dollar falls",
              "record high", "rally", "surge", "soar", "jump", "geopolit", "central bank buying", "inflation fears",
              "yields fall", "yields drop", "escalat", "conflict", "war")
BEAR_WORDS = ("hawkish", "rate hike", "stronger dollar", "dollar rises", "dollar gains", "yields rise", "yields jump",
              "selloff", "sell-off", "slump", "tumble", "plunge", "falls", "drops", "slides", "profit-taking",
              "freefall", "ceasefire", "risk-on")


def _keyword_score(items: list[dict]) -> dict:
    takes, total = [], 0.0
    for i, h in enumerate(items):
        low = h["title"].lower()
        b = sum(w in low for w in BULL_WORDS)
        s = sum(w in low for w in BEAR_WORDS)
        if "gold" not in low and "bullion" not in low and "xau" not in low:
            b, s = s * 0.5, b * 0.5  # a "rally"/"falls" in a non-gold headline (stocks, dollar) cuts the other way weakly
        lean = "bullish" if b > s else "bearish" if s > b else "neutral"
        total += (b > s) - (s > b)
        takes.append({"index": i, "lean": lean, "why": "keyword match"})
    n = max(1, len(items))
    return {"news_score": max(-1, min(1, total / n * 2)),
            "themes": (f"Rough keyword scoring. Press Refresh news for {label()}'s read." if provider() else
                       "Rough keyword scoring (add a free Gemini key in .env for an AI read)."),
            "headline_takes": takes, "event_previews": [], "source": "keywords", "items": items, "events": []}


def score_news(items: list[dict], events: list[dict], force: bool = False, allow_ai: bool = True,
               max_age: float = 6 * 3600) -> dict:
    """The AI runs only when force=True (scheduled calls, the Refresh button). Otherwise the last AI
    result is reused while it is under `max_age`, and keyword scoring fills in when there is none."""
    key = "news"
    with _lock:
        hit = _news_cache.get(key)
    if not force and hit and time.time() - hit[0] < max_age:
        return hit[1]
    if not force or not allow_ai:
        return _keyword_score(items)
    if not items and not events:
        return {"news_score": 0.0, "themes": "No fresh headlines.", "headline_takes": [], "event_previews": [], "source": "none"}
    lines = "\n".join(f"[{i}] {h['time'][5:16].replace('T', ' ')} ET | {h['source']} | {h['title']}"
                      for i, h in enumerate(items))
    evs = "\n".join(f"[{i}] {e['time'][:16].replace('T', ' ')} ET | {e['title']} ({e['impact']}) | forecast "
                    f"{e['forecast'] or '-'} | previous {e['previous'] or '-'}" + (f" | actual {e['actual']}" if e['actual'] else "")
                    for i, e in enumerate(events))
    prompt = (
        f"Headlines from the last day (newest first):\n{lines or '(none)'}\n\n"
        f"Upcoming or recent US data releases:\n{evs or '(none)'}\n\n"
        "1. news_score: the net effect of these headlines on gold for the next session, -1 to +1.\n"
        "2. headline_takes: for the 8-12 headlines that matter most for gold, give the index, lean and a "
        "short reason (under 20 words). Skip irrelevant or duplicate ones.\n"
        "3. event_previews: for each release listed, say which way gold likely moves if the number comes in "
        "hotter/stronger than forecast, and give your lean for gold into the release with a reason (under "
        "30 words). If an actual is already out, judge the surprise instead.\n"
        "4. themes: the dominant story in one or two sentences."
    )
    out = _ask_json(SYSTEM_ANALYST, prompt, NEWS_SCHEMA, effort="low")
    if out is None:
        return _keyword_score(items)
    out["news_score"] = max(-1.0, min(1.0, float(out["news_score"])))
    out["source"] = "ai"
    out["provider"] = f"{label()} ({model_name()})"
    # Keep the exact lists the model saw, so its indexes stay valid later.
    out["items"], out["events"], out["at"] = items, events, time.time()
    with _lock:
        _news_cache[key] = (time.time(), out)
    return out


# ---------------------------------------------------------------- written call

WRITEUP_SCHEMA = {
    "type": "object",
    "properties": {
        "headline": {"type": "string", "description": "One punchy line, under 14 words."},
        "summary": {"type": "string", "description": "3-5 sentences explaining the call."},
        "watch": {"type": "array", "items": {"type": "string"}, "description": "2-4 things that would change the call"},
    },
    "required": ["headline", "summary", "watch"],
    "additionalProperties": False,
}

KIND_LABEL = {
    "ny": "the New York session (08:00-17:00 ET)",
    "overnight": "the overnight Asia and London sessions (18:00-08:00 ET)",
    "asia": "the Asia session only (18:00-02:00 ET)",
    "sunday": "the Sunday-evening reopen gap (versus Friday's close)",
}


def write_call(kind: str, combined: dict, votes: list[dict], levels: dict, news: dict, events: list[dict],
               extra: str = "", use_ai: bool = True) -> dict:
    """The AI write-up, or (use_ai=False, or the AI is unavailable) a quick template from the top votes.
    Cloud runs publish the template first so a call shows up at once; the AI text replaces it a minute later."""
    vote_lines = "\n".join(f"- {v['name']}: vote {v['value']:+.2f} (weight {v['weight']}) - {v['reason']}" for v in votes)
    lvl = "unavailable" if not levels or levels.get("error") else (
        f"call wall {levels['call_wall']}, put wall {levels['put_wall']}, gamma flip {levels['gamma_flip']}, "
        f"max pain {levels['max_pain']}, expected move ±{levels['expected_move']}, regime {levels['regime']}, "
        f"put/call OI {levels['put_call_oi']} (all GC-equivalent, from GLD options)")
    ev = "; ".join(f"{e['time'][5:16].replace('T', ' ')} {e['title']}" for e in events[:6]) or "none"
    prompt = (
        f"Write up the gold call for {KIND_LABEL[kind]}.\n\n"
        f"The model's call is {combined['lean'].upper()} (score {combined['score']:+.2f}; in an in-sample backtest, "
        f"calls like this were right {combined['confidence']:.0%} of the time). Explain this call; do not change it. "
        f"If the votes are split, say so plainly. That percentage is a historical hit rate on the same data the "
        f"model was chosen on, likely optimistic: never call it a probability, a confidence or odds for this call, "
        f"and don't imply certainty.\n\n"
        f"Votes:\n{vote_lines}\n\nOptions levels: {lvl}\n\nNews themes: {news.get('themes', '')}\n\n"
        f"US data in the window: {ev}\n{extra}\n\n"
        "Mention one or two levels worth watching when they are available. No financial advice wording, "
        "no entries, stops or sizing."
    )
    out = _ask_json(SYSTEM_ANALYST, prompt, WRITEUP_SCHEMA, effort="low") if use_ai else None
    if out:
        out["source"] = f"{label()} ({model_name()})"
        return out
    top = sorted(votes, key=lambda v: abs(v["value"] * v["weight"]), reverse=True)[:3]
    grade = f"{combined['grade']} call" if combined.get("grade") else f"score {combined['score']:+.2f}"
    return {
        "headline": f"{combined['lean'].capitalize()} lean · {grade}",
        "summary": " ".join(v["reason"] for v in top),
        "watch": [f"{e['title']} at {e['time'][11:16]} ET" for e in events[:3]],
        "source": "template",
    }
