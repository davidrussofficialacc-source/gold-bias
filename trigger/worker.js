// Gold Bias exact-time trigger (Cloudflare Worker, free plan).
// Cloudflare's cron fires on time; GitHub's own schedule can run 5-20 minutes late. Every quarter hour
// this asks GitHub to start the gold-bias workflow now (workflow_dispatch starts within seconds), so
// the NY call is made at 07:45 ET, the overnight call at 17:30 ET and the Sunday gap call at 10:00 ET
// (preview) and 17:15 ET (final, from the gold tokens' weekend move).
//
// Secret GH_TOKEN: a fine-grained GitHub token with "Actions: Read and write" on the gold-bias repo only.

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
// holds. The password itself is never sent or stored here; signatures expire after 5 minutes.
const TASKS = ["auto", "ny", "overnight", "asia", "sunday", "news"];
const ORIGIN = "https://davidrussofficialacc-source.github.io";
const enc = new TextEncoder();
const hex = buf => [...new Uint8Array(buf)].map(b => b.toString(16).padStart(2, "0")).join("");

async function validSignature(env, task, ts, sig) {
  if (!env.RUN_KEY || typeof sig !== "string") return false;
  if (!Number.isFinite(ts) || Math.abs(Date.now() - ts) > 5 * 60 * 1000) return false;
  const key = await crypto.subtle.importKey("raw", enc.encode(env.RUN_KEY), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const want = hex(await crypto.subtle.sign("HMAC", key, enc.encode(`${task}|${ts}`)));
  if (want.length !== sig.length) return false;
  let diff = 0;
  for (let i = 0; i < want.length; i++) diff |= want.charCodeAt(i) ^ sig.charCodeAt(i);
  return diff === 0;
}

function cors(body, status = 200) {
  return new Response(body === null ? null : JSON.stringify(body), {
    status,
    headers: {
      "Access-Control-Allow-Origin": ORIGIN,
      "Access-Control-Allow-Methods": "POST, OPTIONS",
      "Access-Control-Allow-Headers": "Content-Type",
      "Content-Type": "application/json",
    },
  });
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
      if (!(await validSignature(env, task, Number(ts), sig))) return cors({ ok: false, error: "not authorised" }, 401);
      const ok = await dispatch(env, task);
      return cors(ok ? { ok: true, task } : { ok: false, error: "GitHub refused the run" }, ok ? 200 : 502);
    }
    // Anything else only reports that the worker is alive; it never starts a run.
    const { weekday, hour, minute } = etParts(new Date());
    return new Response(`gold-bias trigger ok - ${weekday} ${hour}:${String(minute).padStart(2, "0")} ET\n`);
  },
};
