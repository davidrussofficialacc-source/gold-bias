// node --test trigger/   (Node 20+; no dependencies)
import { test } from "node:test";
import assert from "node:assert/strict";
import { hmacHex, validSignature, decideRun, expiredNonces, WINDOW_MS, COOLDOWN_MS, NONCE_TTL_MS } from "./auth.js";

const KEY = "run-key-for-tests";
const NOW = 1_800_000_000_000;

test("a correct signature within the window is accepted", async () => {
  const sig = await hmacHex(KEY, `ny|${NOW}`);
  assert.equal(await validSignature(KEY, `ny|${NOW}`, NOW, sig, NOW), true);
  assert.equal(await validSignature(KEY, `ny|${NOW}`, NOW, sig, NOW + WINDOW_MS), true);        // exactly at the edge
});

test("wrong key, wrong message, tampered or malformed signatures are refused", async () => {
  const sig = await hmacHex(KEY, `ny|${NOW}`);
  assert.equal(await validSignature("other-key", `ny|${NOW}`, NOW, sig, NOW), false);
  assert.equal(await validSignature(KEY, `asia|${NOW}`, NOW, sig, NOW), false);                // signature for another task
  const flipped = (sig[0] === "a" ? "b" : "a") + sig.slice(1);
  assert.equal(await validSignature(KEY, `ny|${NOW}`, NOW, flipped, NOW), false);
  assert.equal(await validSignature(KEY, `ny|${NOW}`, NOW, sig.slice(1), NOW), false);         // wrong length
  assert.equal(await validSignature(KEY, `ny|${NOW}`, NOW, undefined, NOW), false);
  assert.equal(await validSignature("", `ny|${NOW}`, NOW, sig, NOW), false);                    // no secret configured
});

test("expired and future timestamps are refused", async () => {
  const sig = await hmacHex(KEY, `ny|${NOW}`);
  assert.equal(await validSignature(KEY, `ny|${NOW}`, NOW, sig, NOW + WINDOW_MS + 1), false);
  assert.equal(await validSignature(KEY, `ny|${NOW}`, NOW, sig, NOW - WINDOW_MS - 1), false);
  assert.equal(await validSignature(KEY, "ny|NaN", NaN, sig, NOW), false);
});

test("each signature works once, and a task has a cooldown", () => {
  assert.equal(decideRun(undefined, undefined, NOW), "ok");
  assert.equal(decideRun(NOW - 1000, undefined, NOW), "replay");                     // same signature again
  assert.equal(decideRun(NOW - WINDOW_MS, undefined, NOW), "replay");                // still inside its window
  assert.equal(decideRun(undefined, NOW - 1000, NOW), "cooldown");                    // new signature, too soon
  assert.equal(decideRun(undefined, NOW - COOLDOWN_MS, NOW), "ok");                   // cooldown over
  assert.equal(decideRun(NOW - NONCE_TTL_MS - 1, undefined, NOW), "ok");              // long forgotten (and expired anyway)
});

test("old signatures are forgotten in small batches", () => {
  const entries = new Map([["n:a", NOW - NONCE_TTL_MS - 5], ["n:b", NOW - 1000], ["n:c", NOW - NONCE_TTL_MS - 1]]);
  assert.deepEqual(expiredNonces(entries, NOW), ["n:a", "n:c"]);
  assert.deepEqual(expiredNonces(entries, NOW, 1), ["n:a"]);
});
