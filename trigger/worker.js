// Gold Bias exact-time trigger (Cloudflare Worker, free plan).
// Cloudflare's cron fires on time; GitHub's own schedule can run 5-20 minutes late. Every quarter hour
// this asks GitHub to start the gold-bias workflow now (workflow_dispatch starts within seconds), so
// the NY call is made at 07:45 ET, the overnight call at 17:30 ET and the Sunday gap call at 10:00 ET.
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

export default {
  async scheduled(event, env, ctx) {
    const when = new Date(event.scheduledTime);
    if (shouldRun(when)) ctx.waitUntil(dispatch(env));
  },
  // Visiting the worker's URL only reports that it's alive; it never starts a run.
  async fetch() {
    const { weekday, hour, minute } = etParts(new Date());
    return new Response(`gold-bias trigger ok - ${weekday} ${hour}:${String(minute).padStart(2, "0")} ET\n`);
  },
};
