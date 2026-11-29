// Gold Bias exact-time trigger (Cloudflare Worker, free plan).
// Cloudflare's cron fires on time; GitHub's own schedule can run 5-20 minutes late. Every quarter hour
// this asks GitHub to start the gold-bias workflow now (workflow_dispatch starts within seconds), so
// the NY call is made at 07:45 ET, the overnight call at 17:30 ET and the Sunday gap call at 10:00 ET
// (preview) and 17:15 ET (final, from the gold tokens' weekend move).
//
// Secret GH_TOKEN: a fine-grained GitHub token with "Actions: Read and write" on the gold-bias repo only.

import { DurableObject } from "cloudflare:workers";
import { enc, hex, validSignature as checkSig, decideRun, expiredNonces } from "./auth.js";

const WORKFLOW = "gold-bias.yml";

function etParts(date) {
  const p = Object.fromEntries(new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York", weekday: "short", hour: "2-digit", minute: "2-digit", hour12: false,
  }).formatToParts(date).map(x => [x.type, x.value]));
  return { weekday: p.weekday, hour: Number(p.hour) % 24, minute: Number(p.minute) };
}

// Saturday has nothing to call, so only refresh the page every 6 hours.
function shouldRun(date) {
  const { weekday, hour, minute } = etParts(date);
  if (weekday === "Sat") return minute < 5 && hour % 6 === 0;
  return true;
}

async function dispatch(env, task = "auto") {
  const r = await fetch(`https://api.github.com/repos/${env.REPO}/actions/workflows/${WORKFLOW}/dispatches`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GH_TOKEN}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "gold-bias-trigger",
    },
    body: JSON.stringify({ ref: "main", inputs: { task } }),
  });
  if (r.status !== 204) {
    console.log(`dispatch failed: ${r.status} ${await r.text()}`);
    return false;
  }
  return true;
}

// ---- in-app "Run" buttons: POST /run {task, ts, sig}
// sig = HMAC-SHA256(key = RUN_KEY, message = `${task}|${ts}`). RUN_KEY (a worker secret) is
// SHA-256("gold-bias-run:" + app password), which the phone computes from the password it already
// holds. The password itself is never sent or stored here. Signatures expire after 5 minutes, each /run
// signature works once, and each task has a 20 s cooldown (auth.js).
const TASKS = ["auto", "ny", "overnight", "asia", "sunday", "news"];
const ORIGIN = "https://davidrussofficialacc-source.github.io";

const validSignature = (env, message, ts, sig) => checkSig(env.RUN_KEY, message, ts, sig);

const CORS = {
  "Access-Control-Allow-Origin": ORIGIN,
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type, X-GB-TS, X-GB-SIG",
  "Access-Control-Expose-Headers": "X-GB-IV",
};

function cors(body, status = 200) {
  return new Response(body === null ? null : JSON.stringify(body), {
    status, headers: { ...CORS, "Content-Type": "application/json" },
  });
}

// ---- encrypted app data, served straight from here so the app doesn't wait ~30s for GitHub Pages.
// The GitHub run uploads state.enc (already AES-encrypted with the app password) with
// sig = HMAC(RUN_KEY, `state|${ts}|${sha256(body)}`). Reads return the same encrypted blob that GitHub
// Pages serves; GET /state?have=<iv> answers 204 when nothing changed, so polling costs almost nothing.
// A Durable Object keeps it: one strongly consistent copy, so a new upload is visible at once everywhere.
export class StateStore extends DurableObject {
  async save(text, ts, iv) {
    const cur = await this.ctx.storage.get("ts");
    if (cur && ts <= cur) return false;              // never go backwards (stale or replayed upload)
    await this.ctx.storage.put({ ts, iv, text });
    return true;
  }
  async load() {
    const m = await this.ctx.storage.get(["ts", "iv", "text"]);
    return { ts: m.get("ts"), iv: m.get("iv"), text: m.get("text") };
  }
  // Other encrypted blobs (journal notes), same rules as the state: newer timestamp wins.
  async saveBlob(name, text, ts, iv) {
    const cur = await this.ctx.storage.get(`${name}:ts`);
    if (cur && ts <= cur) return false;
    await this.ctx.storage.put({ [`${name}:ts`]: ts, [`${name}:iv`]: iv, [`${name}:text`]: text });
    return true;
  }
  async loadBlob(name) {
    const m = await this.ctx.storage.get([`${name}:ts`, `${name}:iv`, `${name}:text`]);
    return { ts: m.get(`${name}:ts`), iv: m.get(`${name}:iv`), text: m.get(`${name}:text`) };
  }
  // One-time /run signatures and a per-task cooldown. A Durable Object handles one request at a time, so two
  // copies of the same request can't both get through.
  async claimRun(sig, task) {
    const now = Date.now();
    const got = await this.ctx.storage.get([`n:${sig}`, `last:${task}`]);
    const verdict = decideRun(got.get(`n:${sig}`), got.get(`last:${task}`), now);
    if (verdict !== "ok") return verdict;
    await this.ctx.storage.put({ [`n:${sig}`]: now, [`last:${task}`]: now });
    const old = expiredNonces(await this.ctx.storage.list({ prefix: "n:" }), now);
    if (old.length) await this.ctx.storage.delete(old);
    return "ok";
  }
}

async function handleState(request, env, url) {
  const store = env.STATE.get(env.STATE.idFromName("main"));
  if (request.method === "GET") {
    const s = await store.load();
    if (!s.text) return cors({ ok: false, error: "nothing uploaded yet" }, 404);
    if (url.searchParams.get("have") === s.iv) return new Response(null, { status: 204, headers: CORS });
    return new Response(s.text, { headers: { ...CORS, "Content-Type": "application/json", "Cache-Control": "no-store", "X-GB-IV": s.iv } });
  }
  if (request.method !== "POST") return cors({ ok: false, error: "GET or POST" }, 405);
  const ts = Number(request.headers.get("X-GB-TS"));
  const text = await request.text();
  if (text.length > 1_500_000) return cors({ ok: false, error: "too large" }, 413);
  const bodyHash = hex(await crypto.subtle.digest("SHA-256", enc.encode(text)));
  if (!(await validSignature(env, `state|${ts}|${bodyHash}`, ts, request.headers.get("X-GB-SIG")))) {
    return cors({ ok: false, error: "not authorised" }, 401);
  }
  let iv;
  try { iv = JSON.parse(text).iv; } catch { return cors({ ok: false, error: "not an encrypted blob" }, 400); }
  if (typeof iv !== "string") return cors({ ok: false, error: "not an encrypted blob" }, 400);
  const saved = await store.save(text, ts, iv);
  return cors({ ok: saved, ...(saved ? {} : { error: "older than the stored copy" }) }, saved ? 200 : 409);
}

// ---- journal notes: GET/POST /notes. The phone encrypts them with the app password (same format as the state)
// and signs uploads with sig = HMAC(RUN_KEY, `notes|${ts}|${sha256(body)}`); this only ever stores ciphertext.
async function handleNotes(request, env, url) {
  const store = env.STATE.get(env.STATE.idFromName("main"));
  if (request.method === "GET") {
    const s = await store.loadBlob("notes");
    if (!s.text) return cors({ ok: false, error: "no notes yet" }, 404);
    if (url.searchParams.get("have") === s.iv) return new Response(null, { status: 204, headers: CORS });
    return new Response(s.text, { headers: { ...CORS, "Content-Type": "application/json", "Cache-Control": "no-store", "X-GB-IV": s.iv } });
  }
  if (request.method !== "POST") return cors({ ok: false, error: "GET or POST" }, 405);
  const ts = Number(request.headers.get("X-GB-TS"));
  const text = await request.text();
  if (text.length > 500_000) return cors({ ok: false, error: "too large" }, 413);
  const bodyHash = hex(await crypto.subtle.digest("SHA-256", enc.encode(text)));
  if (!(await validSignature(env, `notes|${ts}|${bodyHash}`, ts, request.headers.get("X-GB-SIG")))) {
    return cors({ ok: false, error: "not authorised" }, 401);
  }
  let iv;
  try { iv = JSON.parse(text).iv; } catch { return cors({ ok: false, error: "not an encrypted blob" }, 400); }
  if (typeof iv !== "string") return cors({ ok: false, error: "not an encrypted blob" }, 400);
  const saved = await store.saveBlob("notes", text, ts, iv);
  return cors({ ok: saved, ...(saved ? {} : { error: "older than the stored copy" }) }, saved ? 200 : 409);
}

export default {
  async scheduled(event, env, ctx) {
    const when = new Date(event.scheduledTime);
    if (shouldRun(when)) ctx.waitUntil(dispatch(env));
  },
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/run") {
      if (request.method === "OPTIONS") return cors(null, 204);
      if (request.method !== "POST") return cors({ ok: false, error: "POST only" }, 405);
      let body;
      try { body = await request.json(); } catch { return cors({ ok: false, error: "bad request" }, 400); }
      const { task, ts, sig } = body || {};
      if (!TASKS.includes(task)) return cors({ ok: false, error: "unknown task" }, 400);
      if (!(await validSignature(env, `${task}|${Number(ts)}`, Number(ts), sig))) return cors({ ok: false, error: "not authorised" }, 401);
      const verdict = await env.STATE.get(env.STATE.idFromName("main")).claimRun(sig, task);
      if (verdict === "replay") return cors({ ok: false, error: "this request was already used" }, 409);
      if (verdict === "cooldown") return cors({ ok: false, error: "that run was just started; try again in a few seconds" }, 429);
      const ok = await dispatch(env, task);
      return cors(ok ? { ok: true, task } : { ok: false, error: "GitHub refused the run" }, ok ? 200 : 502);
    }
    if (url.pathname === "/state") {
      if (request.method === "OPTIONS") return cors(null, 204);
      return handleState(request, env, url);
    }
    if (url.pathname === "/notes") {
      if (request.method === "OPTIONS") return cors(null, 204);
      return handleNotes(request, env, url);
    }
    // Anything else only reports that the worker is alive; it never starts a run.
    const { weekday, hour, minute } = etParts(new Date());
    return new Response(`gold-bias trigger ok - ${weekday} ${hour}:${String(minute).padStart(2, "0")} ET\n`);
  },
};
