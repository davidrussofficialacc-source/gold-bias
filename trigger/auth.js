// Request authentication for the trigger worker, kept free of Cloudflare imports so `node --test` can check it.
//
// A signed request is HMAC-SHA256(key = RUN_KEY, message), where RUN_KEY = SHA-256("gold-bias-run:" + app password)
// is a worker secret the phone derives from the password it already holds. Signatures carry a timestamp and are
// accepted for 5 minutes; for /run each signature is also single-use (replays are refused), and each task has a
// short cooldown so a stuck button or a replayed request can't start a burst of GitHub runs.

export const enc = new TextEncoder();
export const hex = buf => [...new Uint8Array(buf)].map(b => b.toString(16).padStart(2, "0")).join("");

export const WINDOW_MS = 5 * 60 * 1000;      // how long a signature is accepted
export const COOLDOWN_MS = 20 * 1000;        // minimum gap between two runs of the same task
export const NONCE_TTL_MS = 10 * 60 * 1000;  // remember used signatures a bit longer than WINDOW_MS

export async function hmacHex(secret, message) {
  const key = await crypto.subtle.importKey("raw", enc.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return hex(await crypto.subtle.sign("HMAC", key, enc.encode(message)));
}

export async function validSignature(secret, message, ts, sig, now = Date.now()) {
  if (!secret || typeof sig !== "string") return false;
  if (!Number.isFinite(ts) || Math.abs(now - ts) > WINDOW_MS) return false;   // expired or too far in the future
  const want = await hmacHex(secret, message);
  if (want.length !== sig.length) return false;
  let diff = 0;                                                                // constant-time compare
  for (let i = 0; i < want.length; i++) diff |= want.charCodeAt(i) ^ sig.charCodeAt(i);
  return diff === 0;
}

// What to do with a correctly signed /run request, given what the store remembers.
// usedAt: when this exact signature was last accepted (undefined if never); lastTaskAt: last accepted run of the task.
export function decideRun(usedAt, lastTaskAt, now = Date.now()) {
  if (usedAt !== undefined && now - usedAt < NONCE_TTL_MS) return "replay";
  if (lastTaskAt !== undefined && now - lastTaskAt < COOLDOWN_MS) return "cooldown";
  return "ok";
}

// Keys of remembered signatures that are old enough to forget (at most `limit` per call).
export function expiredNonces(entries, now = Date.now(), limit = 100) {
  const out = [];
  for (const [k, t] of entries) {
    if (now - t > NONCE_TTL_MS) out.push(k);
    if (out.length >= limit) break;
  }
  return out;
}
