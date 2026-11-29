# Gold Bias — Audit Report (Phase 1: audit and baseline)

Date: 2026-11-29. Scope: the whole repository at commit `4f06675` plus the running services (GitHub Actions,
Cloudflare Worker, published state). **No code was changed in Phase 1.** Every finding below was checked
against the source or measured. Each one is labelled:

- **Confirmed:** verified in the code or measured.
- **Confirmed, low impact:** real, but it barely changes anything.
- **Potential:** plausible, not yet proven.
- **Not an issue:** checked, and fine.

Where the external review was wrong or overstated, this report says so.

**Progress:**
- **Step 1 done (commit `6e43842`).** G1 is fixed (append-only record). S1 is fixed (NY 08:00–17:00). G3 is mostly fixed: grading and model versions, reference and end timestamps, and the delayed flag are now stored. M1 is addressed by freezing model v1; the live record is now the clean test.
- 14 Python tests were added and pass locally and in CI. See CHANGELOG.md.
- **Step 2 done.**
  - M1: everything is labelled in-sample, and a post-freeze out-of-sample slot was added.
  - M2: the research scripts and the candidate log are now in `research/`.
  - M3: baselines are measured on the same sessions, plus always-bearish and previous-session baselines.
  - M4: Wilson and block-bootstrap intervals. The bootstrap came out within ~1 point of Wilson.
  - G2: directional and neutral stats are split.
  - Also added `RESEARCH_METHODOLOGY.md`. 22 Python tests in total.
- **Step 3 done.**
  - S3: `sessions.py` is now the single source.
  - Leakage and DST tests added. Vault tests added (fills part of the testing gap).
  - **New finding:** the backtest skipped Sunday-evening overnight and Asia sessions that the app calls live. On those sessions the models had no edge, and the calls now report that. 44 Python tests in total.
- **Step 4 done.**
  - D1/D2: inputs are tracked per call (missing, stale, fallback), and a call is refused below 50% of the model's weight or without a fresh gold price.
  - Stale GVZ is flagged. Thin (holiday) sessions are flagged at grading.
  - P1/P2: pipeline status record, System status card and stale-data banner.
  - Still open: OHLC sanity checks and duplicate-bar checks on intraday data (D3); per-stage latency monitoring (deliberately skipped).
  - 56 Python tests in total.
- **Step 5 done (security).**
  - X1/X2: 600k PBKDF2, with the round count read from each file and format checks in all three readers.
  - X4: http(s)-only news links. X5: Content-Security-Policy.
  - X7: single-use `/run` signatures plus a 20 s cooldown, verified live.
  - X9: third-party actions SHA-pinned. X10: `requirements.lock`.
  - WebView file and content access explicitly off.
  - **Kept as documented design choices:** X3 (password in browser storage, mitigated by the CSP) and X6 (Android prefs, no Keystore).
  - `SECURITY.md` and `TESTING.md` written. 58 Python + 5 Node tests.

---

## 1. Baseline

| Check | Result |
|---|---|
| Python byte-compile, all 10 modules (local Python 3.14.7) | all compile |
| `node --check trigger/worker.js` (Node 24.21) | syntax ok |
| Python unit tests | **none exist** |
| Python linter (pyflakes, ruff) | not installed; **not run** |
| Android unit tests (JUnit, CI only: Gradle is not installed locally) | 9 tests in `VaultTest`, `WidgetDataTest`. Passed in CI run 46256354491; **not run locally** |
| Android emulator smoke test (CI) | passes: app runs, job and alarm scheduled, background check runs, widget registered, no crashes |
| CI history | gold-bias: last 20 runs succeeded. retest: 2/2 succeeded. android: 3 of the last 10 not green (1 smoke-test bug fixed today, 2 cancelled) |
| Dependency pinning | `requirements.txt` has no versions except `anthropic>=2.0`. CI builds on Python 3.12, local is 3.14 |
| Live record | 4 calls logged, **0 graded**. All live accuracy panels show "too early" |

---

## 2. Architecture map

```
Cloudflare Worker (trigger/worker.js)
  cron every 15 min ─► GitHub workflow_dispatch (gold-bias.yml, task=auto)
  POST /run  (HMAC-signed by the app) ─► workflow_dispatch(task)
  GET/POST /state  ◄── encrypted state, stored in a Durable Object

GitHub Actions: gold-bias.yml ─► cloud_run.py
  1. restore data.enc (SQLite call log + caches) from the `pages` branch
  2. server.tick()  ─► engine (votes, profiles) ─► data (Yahoo, Treasury, CFTC, ForexFactory, RSS)
                    ─► ranges (expected range)  ─► ai (Gemini: news score, write-up)
                    ─► store (SQLite: calls, grading, alerts)
  3. write index.html + state.enc + data.enc (vault.py AES-GCM) ─► `pages` branch (push-pages.sh)
                                                                ─► Worker /state (signed upload)
  4. second pass (--phase ai): AI write-ups, publish again

retest.yml (monthly) ─► backtest.py ─► model_stats.json (committed to main)

Clients: static/index.html (decrypts in the browser) — GitHub Pages and the Android WebView
         android/ (Java): MainActivity (WebView + JS bridge), Checker (fetch, decrypt, notify),
         Schedule/AlarmReceiver/CheckJob (timing), Alerts, Calls, Widget/WidgetData
```

| Responsibility | Where |
|---|---|
| Data fetching / normalisation | `data.py`: `history`, `snapshot`, `price_at`, `move_since`, `real_yields`, `gold_levels`, `calendar`, `headlines` |
| Factor votes, model profiles, lean, rated confidence | `engine.py`: `macro_votes`, `session_votes`, `sunday_votes`, `PROFILES`, `apply_profile`, `combine`, `rate` |
| Session windows (live) | `engine.py`: `ny_window`, `overnight_window`, `asia_window`, `sunday_window`, `current_session` |
| Session windows (backtest) | `backtest.py`: `ny_session_dataset`, `overnight_dataset`, `sunday_datasets`; `ranges.py`: `session_moves` (**a separate copy**) |
| Expected range | `ranges.py`: `session_range`, `fit_k`, `walk_forward`, `big_events` |
| Making calls, schedule, alerts | `server.py`: `make_call`, `ensure`, `tick`, `call_alert`, `health_alerts`, `weekly_recap`, `range_alerts` |
| Grading and stats | `store.py`: `grade_pending`, `stats`, `live_vs_tested`, `range_stats`, `research_status`, `week_summary` |
| Encryption | `vault.py`; browser `decryptBlob` in `static/index.html`; `android/.../Vault.java` |
| Backtest and model stats | `backtest.py` (sections A–F) → `model_stats.json` |
| Run auth / state store | `trigger/worker.js`: `validSignature`, `handleState`, `StateStore` |

---

## 3. Research methodology findings

**M1 — Model selection bias. Confirmed, high importance.**
- At least ~40 candidate models and feature screens were tried during development, all on the **same** ~2-year hourly window (Jul 2024 – Nov 2026). Examples:
  - NY: 4 weightings plus 9 single-factor screens.
  - Overnight: 5 variants, with the drift size tuned on one half.
  - Asia: about 8 screens plus models.
  - Sunday: 6 combinations plus token variants.
  - London: 9 candidates.
- `model_stats.json`, which the app shows as "% right in testing", is computed on that same window.
- The "beat always-bullish in both halves" rule reduces the risk of a lucky pick but doesn't remove it.
- **There is no untouched historical holdout.** Every hour of available hourly data was used to choose the models.
- Free hourly gold data (Yahoo) only reaches back ~730 days, so a clean historical holdout can't be created now.
- The only clean test left is **prospective live observation** after the models are frozen.

**M2 — The research record isn't in the repository. Confirmed.**
The candidate searches (`candidates.py`, `ny_asia.py`, `asia_models.py`, `sunday_explore.py`, `paxg_*.py`, `london_test.py`, `range_*.py`, `newsdays.py`, `breaks.py`) live only in a temporary folder that can be wiped. The count above is reconstructed from them.

**M3 — The always-bullish baseline used a different session set. Confirmed, low impact.**
- `backtest.model_stats` computes `always_bullish` over **all** sessions that moved. The model's hit rate only covers sessions where it made a directional call.
- Measured on the same sessions instead:

  | Model | Model | Always-bullish, all sessions | Always-bullish, same sessions |
  |---|---|---|---|
  | NY | 57.8% | 52.2% | 52.8% |
  | Overnight | 61.8% | 57.8% | 58.0% |
  | Asia | 61.8% | 51.1% | 52.3% |

- The gap is at most 1.2 points and doesn't change any conclusion.
- The earlier review brief I wrote labelled this column "same sessions", which was **wrong**.
- Always-bearish, abstain and previous-session baselines are not reported at all.

**M4 — Confidence intervals. The simple interval is fine; dependence is not handled. Potential.**
- The current ±1.96·√(0.25/n) interval is nearly identical to Wilson's at these sample sizes. NY: ±4.8% vs Wilson 53.0–62.5%.
- It does assume independent sessions. Back-to-back sessions in the same market regime aren't independent, so the true uncertainty is probably somewhat wider.
- A block bootstrap would show by how much. This has not been measured yet.

**M5 — The event-day range widening (×1.5) was fitted on all event days. Confirmed, disclosed.**
- The earlier-half → later-half check (×1.6 fitted, 76% coverage on the later days) is the honest out-of-sample number.
- ×1.5 itself is in-sample.

**M6 — Leakage review.**

| Item | Verdict | Evidence |
|---|---|---|
| NY features use only data before the session | Not an issue | `ny_session_dataset` uses the previous trading day's snapshot and the overnight move up to the 08:00 bar |
| Overnight/Asia features use day-d closes (all before 18:00 ET) | Not an issue | `overnight_dataset` keys on day d. The call is made at 17:30 |
| Forward-filled daily data | Not an issue | `load_daily` only carries values forward, never backward |
| Range walk-forward chronology | Not an issue | `walk_forward` fits k on `z.iloc[:i]` (strictly earlier sessions). GVZ is taken from the prior close (`asof(d-1)` for NY) |
| Same-day Treasury real yield in the overnight backtest | **Potential** | The backtest always uses day d's official figure. Live falls back to the TIP ETF if Treasury hasn't published by call time. Recent live calls show "Treasury", but none were made exactly at 17:30, so whether it's published by then is unverified |
| Trend vote: live uses the current price, backtest uses the prior close | **Confirmed, minor mismatch** (not leakage) | `data.snapshot` builds the SMA from daily closes, including today's partial bar |
| DST | Not an issue in code; **untested** | Windows are built with `zoneinfo` `America/New_York`; the worker uses `Intl` with the same zone |
| US holidays / shortened sessions | **Potential** | No holiday handling anywhere. Shortened sessions are called and graded like normal ones |
| Duplicates / out-of-order bars | **Potential** | Daily data is de-duplicated; hourly and 15-minute data are not checked |

---

## 4. Session alignment

**S1 — The NY live session doesn't match the backtest. Confirmed, material.**
- The backtest (`backtest.ny_session_dataset`, and `ranges.session_moves`) measures from the **08:00** hourly open to 17:00.
- Live grading (`store.grade_pending`) uses `price_at(max(start, created), "after")` with `start` = 08:20. That returns the open of the first 15-minute bar at or after 08:20, which is the **08:30** bar.
- So live calls are graded from 08:30, which is exactly when CPI and jobs reports are released. The backtest instead includes the 08:00–08:30 run-up.
- Measured on the last 48 days of 15-minute data, the two definitions disagree on direction on **10% of days**. The median difference is 0.15% vs a median move of 0.52%.
- The range model also assumes 8.67 h for NY but is fitted on 9 h moves. That makes the live NY range slightly wide (minor).
- **Simplest fix:** move the live NY window to 08:00–17:00. The call is already made by 07:50, so this matches the backtest exactly.

**S2 — Overnight, Asia and Sunday boundaries match. Not an issue.**
- Overnight and Asia: both measure from the 18:00 open. Live, `max(start, created)` lands on 18:00 because the call is made at 17:30.
- Sunday: both use the last price before Friday 17:00.

**S3 — Session definitions are duplicated. Confirmed.**
They exist in three places: the `engine.*_window` functions, `backtest.py`, and `ranges.session_moves`. That duplication is what let S1 happen unnoticed.

---

## 5. Grading findings

**G1 — The live record can be overwritten. Confirmed, high importance.**
- `server.make_call(..., replace=True)` runs `INSERT OR REPLACE`. It's used by the in-app Run buttons, and by `ensure()` when an early call is remade at its scheduled time.
- So a published call can be silently replaced by a later one for the same day.
- That breaks "past predictions are never modified", and it is the one thing the live record (the only clean test, see M1) must guarantee.

**G2 — Neutral and directional results are mixed in the headline rings. Confirmed.**
- `store.stats()` computes `hit_rate = wins / (wins + losses)` over **all** calls, including neutral calls, which are graded by a different rule (move < 0.40%).
- The Record-tab rings use these numbers. `live_vs_tested` correctly excludes neutral calls.

**G3 — No grading version, and no reference timestamps. Confirmed.**
- Grading stores `ref_price`, `end_price`, `move` and `result`, but not:
  - the timestamps of those prices;
  - the rule version or thresholds;
  - whether the call was delayed or manual.
- `created` and `start` are kept, so a delay can be reconstructed.

**G4 — Threshold boundaries are consistent but untested. Confirmed (no tests).**
- Flat means |move| < 0.10%, so exactly 0.10% counts as directional. Neutral wins when |move| < 0.40%.

**Good time to fix G1–G3.**
There are **0 graded live calls**, so grading can be versioned and corrected now without touching any real history.

---

## 6. Data quality findings

**D1 — Missing factors are dropped silently. Confirmed.**
- If a ticker fails, `data.snapshot` stores `{"error": ...}`. `engine.macro_votes` then skips that vote, and `combine` re-normalises over the votes that remain.
- The call goes out with fewer inputs, but nothing in the payload, UI or notification says so.
- (The review's wording, "treated as neutral", is not quite right: the factor is *dropped*, which can shift the score more than a neutral vote would.)

**D2 — No staleness checks on prices. Confirmed.**
- `snapshot` uses the last 15-minute bar without checking its age. Holidays and Yahoo outages would look current.
- `real10` has a freshness flag. GVZ (ranges) and the options levels don't.
- `range_alerts` does check data age (40 minutes).

**D3 — No validation of OHLC data, duplicate timestamps or bar gaps on intraday data. Potential.**

---

## 7. Reliability findings

**P1 — No pipeline status record. Confirmed.**
- Failures produce a "problem" alert (`ensure` failure path). The state carries `now` and the last 12 log lines.
- There is no `last_success` / `last_attempt`.
- A successful Worker dispatch doesn't confirm that the run worked.

**P2 — Stale data isn't flagged prominently in the UI. Potential.**
The page shows the data time, but has no stale-data banner.

**P3 — The phone watchdog is independent of GitHub. Not an issue.**
- `Checker.notifyMissing` runs on the phone and fires when no call arrives after the alarm retries, whatever the cause.
- It can't tell *why* a call is missing.

**P4 — Latency was measured once by hand (~22 s from tap to call). Not monitored continuously.**

---

## 8. Security findings

Encryption design (`vault.py`, browser, Android):
- AES-256-GCM, with a random 16-byte salt and random 12-byte IV for every encryption (`os.urandom`). The GCM tag is verified on every decrypt.
- Wrong passwords and tampered data fail with an exception and no partial output.
- No IV reuse is possible under one key, because the key is re-derived from a fresh salt every time.

| ID | Finding | Verdict |
|---|---|---|
| X1 | **Offline password guessing.** `state.enc` is public. PBKDF2-SHA256 at 310k rounds is below the current OWASP guidance (600k). Security therefore rests almost entirely on the app password being unguessable | Confirmed design risk (not a bug) |
| X2 | `vault.decrypt` and the clients ignore the blob's `v` and `rounds` fields, so raising rounds needs a coordinated, versioned change | Confirmed |
| X3 | **The web page stores the password in plain text in `localStorage` (`gb_pw`).** Any script injection on the page can read it. On Android, the WebView copy also sits in app-private storage | Confirmed |
| X4 | News links render `href` from RSS without a scheme check, so a `javascript:` link in a feed would run on tap and could read X3's password | Potential (needs a malicious feed item); easy fix |
| X5 | No Content-Security-Policy on the page. External resources are Google Fonts CSS only, no third-party scripts | Potential hardening |
| X6 | Android keeps the password in plain `SharedPreferences` (app-private, `allowBackup=false`). Exposed only on a rooted or compromised phone. Keystore-backed storage is possible | Confirmed, low |
| X7 | **`/run` replay:** a signed request stays valid for 5 minutes with no nonce, so a captured request can be replayed to start extra runs. It can't read or change data, and capturing one requires breaking TLS or owning the device | Confirmed, low |
| X8 | `/state` upload replay is blocked (monotonic timestamp, 409) | Not an issue (tested earlier) |
| X9 | **GitHub Actions:** third-party actions (`gradle/actions`, `reactivecircus/android-emulator-runner`) are pinned to tags, not commit SHAs. Permissions: `contents: write` only where needed (pages push, re-test commit); android is read-only. The published folder is built fresh (no `.git` copied), so no token leaks into Pages | Confirmed (pinning); permissions ok |
| X10 | Unpinned Python dependencies. A compromised or broken release would be picked up on the next cache miss | Confirmed |
| X11 | Local `server.py`: deterministic 180-day session cookie and trusts `X-Forwarded-Proto` for the Secure flag. Bound to `127.0.0.1` only | Not an issue in this deployment (localhost) |
| X12 | Android WebView JS bridge exposes only `setPw`. In-app navigation is limited to the site prefix; everything else opens externally. Content is same-repo only, no third-party scripts | Not an issue (low) |

---

## 9. Testing gaps

- There are no tests for:
  - grading;
  - session windows, DST, or the live/backtest alignment;
  - range calculation;
  - data validation;
  - the Python side of the vault;
  - the Worker.
- The Android unit tests cover decryption, alerts, schedule slots and the widget logic.
- S1 and G1 both survived because nothing tests these paths.

---

## 10. Recommended plan (my judgement, for approval)

Ordered by value for a one-person app, not by the review's numbering.

1. **Protect the live record (G1), freeze model v1, align NY (S1).**
   - Calls become append-only: manual and early runs are kept as versions, and only the scheduled call is graded.
   - Add a model version and grading version to every call, and store reference timestamps and a delayed flag (G3).
   - Move NY to 08:00–17:00.
   - Do this before the first live call is graded.
2. **Honest reporting.**
   - Label all historical numbers "in-sample (selection-biased)".
   - Separate directional and neutral stats (G2).
   - Add same-session, always-bearish and abstain baselines (M3).
   - Use Wilson intervals, with a block-bootstrap check of how much wider they get.
   - Move the research scripts into `research/` with a log of candidates (M2).
   - Write `RESEARCH_METHODOLOGY.md`.
3. **Single source for session definitions (S3), plus a Python test suite.** Cover grading boundaries, sessions/DST, range walk-forward chronology, and vault tamper/wrong-password cases.
4. **Data quality.**
   - Record missing and stale factors in each call, and show them (D1, D2).
   - Add a stale-state banner and a pipeline status record (P1, P2).
   - Handle holidays.
5. **Security quick wins.**
   - Nonce for `/run` (X7).
   - Link scheme check and a CSP (X4, X5).
   - SHA-pin third-party actions (X9).
   - Pin Python dependencies (X10).
   - A versioned move to 600k PBKDF2 rounds (X1, X2).
   - Optional: Android Keystore (X6). Consider not keeping the password in `localStorage` at all (X3). That needs a design choice: re-enter the password per session vs. convenience.
6. **Documentation:** `TESTING.md`, `SECURITY.md`, `CHANGELOG.md`.

**Parts of the external prompt I'd scale down:**
- Continuous p95 latency dashboards and per-stage timing across GitHub, Cloudflare and the phone: a lot of plumbing for one user. A simple status record (item 4) covers the real need.
- A full Android test matrix (reboot, offline, background restrictions): the emulator smoke test already covers launch, scheduling, reboot re-scheduling and crashes.

**Note: this report is not committed.**
The repository is public, and this report describes unfixed weaknesses (X3, X4, X7). I suggest committing it after the security quick wins land, or keeping security details out of the public copy.
