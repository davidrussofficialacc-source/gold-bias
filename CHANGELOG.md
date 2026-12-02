# Changelog

## 2026-12-02 — Last good walls, error ageing, your time zone, terms explained, backup gold price

- **London in the brief (no call).** The overnight and Asia briefs now have a London row: 02:00–08:00 ET (in your time too), "no call", and the base rate. None of the 9 tested London methods beat always-bullish; gold rose in about 56% of London sessions over 2 years (in-sample). The row also shows how gold has moved since the London open, from the app's own chart data. The overnight notification gets one line saying the same. No London lean is given, because there's no tested way to make one.
- **Live vs backtest chart (Record tab).** Each call type now has a small chart of its live hit rate after every graded directional call: green and red dots for right and wrong, with a shaded 95% band showing where the real rate likely is. A dashed line marks the backtest rate (in-sample) and a dotted line marks always-bullish in the backtest; the note under the chart also gives always-bullish on the same live sessions. Markers show the 15, 50 and 100-call checkpoints. Data: `live_vs_tested[kind].series` and `tested_ab` (`store.live_vs_tested`).
- **London tile** on the Today tab, after Asia. It reads "NO CALL" and shows "starts in 7h", "live · +0.56%" or "ended · +0.31%". Tapping it opens the overnight brief at its London row.
- **Header clock** shows one time zone even in "Both" mode, so it doesn't run into the price on a phone.
- **Phone notifications in your time (`usertime.py`).** The app saves your time zone into your encrypted notes (`__settings__`) when you open it, and again when you change Record → Display. Cloud-written texts then say e.g. "08:00–17:00 ET (21:00–06:00 GMT+8)":
  - call briefs (session window, data releases inside it, preview remake time);
  - data-release heads-ups;
  - range breaks;
  - holiday notices.

  With Display set to "My time", they show only your time. Zones are written as GMT offsets, because abbreviations are ambiguous (Manila's is "PST").
- **Safer note saving:** a save now stops if the latest notes can't be read first. Before, a failed read could upload an empty set over your notes.
- **"Levels changed" after junk walls:** if the walls saved for that alert are far from the price (this morning's 6,312), the next good set is recorded quietly instead of producing a confusing "6,312 → 3,720" alert.
- **Last good options walls are kept.** Open interest only updates after each US close, so walls built during the latest US session are as current as any. When Yahoo blanks the options data (as it did before the open today), the app carries the latest good set forward, labelled "from Tue 3:30 PM", if it was built during or after that session. The NY call at 07:35 ET (before the open) therefore no longer loses its walls for the forward test. Saved in `data/levels_good.json` (kept between cloud runs).
- **Old errors stop looking current.** When the same step works again (e.g. an Asia call after "asia run" failed), the last problem is marked resolved. System status then shows it greyed as "fixed since", with its age. The stale-data banner only quotes unresolved problems.
- **Your time zone.** Record tab → Display: show times in New York time, your own time (e.g. GMT+8) or both. Tapping the clock at the top also switches. This covers call, session, brief, note, alert and status times, plus chart axes. Remembered on this device only. Sessions themselves are unchanged (New York time).
- **Terms explained.** The first mention of each term in a card is dotted; tap it for a plain explanation (overnight, Asia, London, flat, in-sample, always bullish, conviction, preview, expected range, walls, gamma flip, max pain, GVZ, checkpoint, frozen…). The full list is at the bottom of the Record tab.
- **Backup gold price (`backup.py`).** The PAXG gold token from Coinbase, falling back to Kraken and then Bitstamp (free, no key). It is a cross-check only: calls and grading still use Yahoo's gold futures, so model v1 and grading rule v1 are unchanged.
  - Each run compares the two over the last 2 hours. It warns (once a day) if Yahoo is late while gold trades, or if the moves differ by more than 0.3 points.
  - Each graded session also records the token's move. A brief shows "Check this grade" if the token gives a different result.
  - The result shows in System status.
- **Tests:** `tests/test_backup.py` (8), plus tests for the walls fallback and for levels with no open interest. 121 Python tests in total.

## 2026-12-02 — London on the TradingView chart

- **Fix: junk options levels.** Before the US open on 2026-12-02, Yahoo showed zero open interest on every near GLD strike. The app still built "walls" from a few odd far-away rows (both walls 6301 with gold at 3655; max pain 2985). Now levels are skipped unless at least 10 strikes within 10% of the price have open interest, and each wall must be on its own side of the price. When they're skipped, the Levels tab says why, and the TradingView script still comes with sessions, calls and the tested range, plus a note to copy again after the US open. No calls were affected: the model gives the options vote zero weight. The walls already recorded for the forward test (30 Nov, 1 Dec) were checked and are sensible.
- **London session (02:00–08:00 ET) on the chart:** green shading, plus a dotted line at London's opening price labelled "no call". This is for orientation only. The app makes no London call: all 9 London candidates failed the research (none beat always-bullish in both halves; `research/CANDIDATES.md`). The grey "rest of overnight" shading is now this green London shading.

## 2026-11-30 — TradingView script: spot charts, sessions, calls

- **Works on spot gold (XAUUSD) and any gold contract.** The levels are gold futures prices. The script now measures the chart's own price at the moment the levels were made (on 15-minute bars, whatever the chart's timeframe) and shifts every level by the gap, e.g. about −$20 on XAUUSD. Inputs → Chart can turn this Off or set a Manual shift. A chart that isn't gold shows a warning instead of misplaced lines.
- **Sessions, worked out by TradingView itself** (so they keep updating after the levels go stale):
  - shading for New York (08:00–17:00 ET), Asia (18:00–02:00) and the rest of the overnight session;
  - each session's opening price, which is the price calls are graded from;
  - the ±0.1% flat zone around it.
  - Shown on 1- to 60-minute charts.
- **Calls in the corner box:** each current call with its lean, conviction and in-sample backtest record, exactly as in the app. While a session is live, the box also shows how this chart has moved since the session's reference price ("so far +0.21%: going its way"). After the session ends it says "ended", and the app's grade remains the official result. Sunday-gap calls show no "so far" because the market is shut.
- **Honest styling:** untested levels (walls, flip, max pain, options expected move) are dashed; the tested session range is solid. Each label shows the level's distance from the current price.
- **Tests:** 5 more script tests (`tests/test_levels.py`). Checked in TradingView's live Pine checker, which flagged a planted error and nothing else.

## 2026-11-30 — Notes backup, export, your own price alerts; public logs

- **Notes backup (`usernotes.py`):** each cloud run copies the encrypted notes blob unchanged to `notes.enc` (published next to the other encrypted files). If the worker's copy is missing, the last backup is put back automatically. The status is shown in System status.
- **Your price alerts:** a Levels-tab card to set "gold above / below X" with a note. They are stored in the encrypted notes (`__alerts__`).
  - Each cloud run checks them against every 15-minute high and low since the alert was set, so a spike between runs isn't missed.
  - Each alert fires once, as a "price" notification on the Market alerts channel.
- **Export:** Record tab → "Export calls + notes" gives a CSV of every official call: result, move, prices, range, model and grading versions, and your journal tag and note. In the browser it downloads; on the phone it opens Android's share sheet (needs the new APK). Data comes from `export.enc` / `/api/export`.
- **Privacy:** cloud runs no longer print calls to the GitHub Actions log, which is public in a public repo. The 110 old logs that did were deleted (with your OK). Decision recorded: the repository stays public (ROADMAP "Won't do").
- **Tests:** `tests/test_usernotes.py` (9), plus 2 log-privacy tests. 105 Python tests in total.

## 2026-11-30 — Bad-price checks, monthly report, journal review, widget, Keystore

- **Bad-price checks (`data.clean_bars`, AUDIT D3):** every download is sorted into time order.
  - Dropped: duplicate timestamps, and bars with missing, infinite, zero or negative prices, a high below the low, or an open/close outside the high-low range.
  - What was removed is counted in System status ("Bad price bars removed this run"). Nothing is filled in.
- **Monthly report:** on the 1st (from 09:30 ET), one notification covering:
  - the past month, per type;
  - range coverage;
  - the live record so far vs the backtest;
  - research progress;
  - the next checkpoint.
- **Journal:**
  - notes can be tagged Followed / Skipped / Went against;
  - a new Journal card (Record tab) lists notes with each call's result, filterable, and compares how often the calls you followed vs skipped were right.
- **Phone (next APK):**
  - the widget shows the expected range and a countdown ("live · 3h 12m left", "starts in 20m");
  - the saved password is sealed with an Android Keystore key. Old saved passwords move over automatically, and if the Keystore is unavailable the old storage is used;
  - "report" alerts go to the Results channel;
  - the emulator test now checks the Keystore round trip.
- **Tests:** `tests/test_data.py` (4) and a monthly report test. 95 Python tests in total.

## 2026-11-30 — Roadmap, session replay, journal notes, more alerts

- **`ROADMAP.md`:** the full list of improvements (Now / Next / Later / Won't do), plus pre-set checkpoints. Each checkpoint now sends a "Checkpoint" alert when reached, so reviews happen on schedule:
  - live record at 15 / 50 / 100 calls per type;
  - walls, news and big data days at 30 cases;
  - Sunday evenings at 20 calls;
  - range coverage at 50 sessions.
- **Session replay:** grading saves the session's 15-minute path (`payload.path`). Past briefs draw it over the shaded expected range, with the walls marked.
- **Journal notes:** a notes box on every brief.
  - Notes are encrypted in the browser with the app password (same format as the data, 600k rounds) and stored on the worker at `/notes` (signed uploads, newer-wins, max 500 KB). The worker only holds ciphertext.
  - Notes are included in Copy brief.
  - The local server keeps them in `data/notes.json`.
- **New alerts:**
  - *TradingView levels changed:* the walls moved at least 0.3%, at most once a day.
  - *Data release ahead:* up to 20 minutes before a high-impact US release, with the live call.
  - *Gold reached a wall:* during NY, labelled untested.
  - *Checkpoint reached.*
- **Phone:** five notification channels, so any type can be muted in Android settings:
  - Calls and briefs;
  - Results and recaps;
  - Problems;
  - Market alerts;
  - Checkpoints.
- **Fix found while building:** the notes code referenced `STATE_URL` before its declaration, which would have stopped the page loading. Caught by a check before release.
- **Tests:** `tests/test_alerts.py` (8), plus Android `eachAlertKindHasItsChannel`. 90 Python tests in total.

## 2026-11-29 — TradingView script rebuilt; options walls forward test

- **TradingView script (`server.pine_script`):**
  - **One switch per group** (walls, flip, max pain, expected move, session range) controls the line, its label and its price-scale tag together. Before, turning a line off in TradingView's Style tab left its label behind.
  - **Labels stay pinned to the right edge** on every new bar. Before, they were placed once and drifted into the middle of the chart.
  - **Lines start when the levels were made** (`xloc.bar_time`), instead of being painted across past bars.
  - **The age notice is a fixed corner box.** It turns red after 24 h.
  - **New:** the app's tested session range (high/low) as an optional pair of lines. The GLD expected move is now off by default and labelled untested.
- **Options walls forward test (`levels_test.py`), rule fixed before any results:**
  - **Touch:** on each graded NY session, price came within 0.05% of the call or put wall.
  - **Held:** the session then closed back on the starting side.
  - **Decoys:** the same test on levels half an expected range away from each wall.
  - Results go in `payload.level_test`; the summary is in `research_status().walls`. The app's Research panel shows progress; judging needs 30 touched walls.
- The Levels tab now labels the walls "untested".
- **Fix, same day:**
  - Lines are anchored to the first bar at or after generation (`xloc.bar_index`). When the generation time fell in a market closure, the time-anchored lines collapsed into one vertical stroke.
  - Levels within 0.3% of each other now share one stacked label instead of overprinting.
  - Checked in TradingView's live Pine checker, which flagged a planted error and nothing else.
- **Tests:** `tests/test_levels.py` (8). 81 Python tests in total.

## 2026-11-29 — Holiday calendar, past briefs, brief notifications

- **`trading_calendar.py`:** COMEX gold holidays, computed from the holiday rules (Easter for Good Friday; weekend holidays observed on the nearest weekday). Checked against ~2 years of hourly data (`research/calendar_check.py`).
  - **Closed days:** no NY call, no overnight/Asia call the evening before, and no Sunday gap call if the closure falls on the Monday (`sessions.has_session`).
  - **Short days:** calls are labelled ("Short session (Christmas Eve)…") in the brief, the notification and the AI write-up.
  - **Alerts and status:** a heads-up alert goes out up to 3 days before each closure, and the live session reads "Holiday (Christmas)".
  - **Schedule:** "Next call" uses the server's holiday-aware list (`state.upcoming`).
  - **Phone:** the server publishes `state.quiet_slots`, and the phone's missing-call watchdog stays quiet on those slots. Ships in the next APK.
- **Past briefs:** each run publishes `briefs.enc`, the last 120 official calls trimmed to what the Brief card needs (also at `/api/briefs`). The Brief card has a ‹ date › picker, loaded only when used. Past briefs show their result: win/loss, move, prices, and whether the range held.
- **Brief notifications (`brief.py`):** each new call's notification is its brief.
  - Title: session, lean and conviction.
  - Text: the backtest record vs always bullish, session hours, range, the factors for and against, high-impact data, and any warnings.
- **Tests:** `tests/test_calendar.py` (10), `tests/test_brief.py` (5), plus Android `holidaySlotsAreQuiet`. 73 Python tests in total.

## 2026-11-29 — Audit step 5: security

Findings X1–X10 in AUDIT_REPORT.md.

- **Worker `/run`:**
  - each signed request works **once** (a replay gets 409);
  - each task has a **20 s cooldown** (429), held in the Durable Object;
  - the auth logic moved to `trigger/auth.js`, with `node --test` tests;
  - deployed and checked live: 200 / 409 / 429 / 401.
- **Web page:**
  - **Content-Security-Policy**: scripts, connections and fonts only from the site, the Worker and Google Fonts;
  - news links limited to http(s);
  - single quotes escaped too.
- **Encryption:** new files use **600,000 PBKDF2 rounds** (was 310,000).
  - Every reader (Python, browser, Android) takes the round count from the file and refuses unknown formats or out-of-range counts, so existing files and the key backup still open.
  - Also fixed: `vault._key` captured the round count when the module loaded (found by a new test).
- **Supply chain:**
  - third-party actions pinned to commit SHAs;
  - Python packages pinned in `requirements.lock`, now used by all three workflows (it is also the venv cache key);
  - Worker tests added to CI.
- **Android:** WebView file and content access set off explicitly. Ships with the next APK, along with the format checks in `Vault.java` and the widget wording from step 2.
- **Docs:** `SECURITY.md` and `TESTING.md` added.

## 2026-11-29 — Audit step 4: data quality and pipeline status

Findings D1–D3, P1 and P2 in AUDIT_REPORT.md.

- **`quality.py`: every call records `payload.inputs`.**
  - It lists which of the model's inputs were missing, stale or on a fallback (e.g. the TIP ETF instead of Treasury real yields), each input's data age, and the share of the model's weight that was usable.
  - Stale limits while gold trades: 1.5 h for gold, silver and S&P futures; 3 h for the dollar. Day-only markets, and anything outside trading hours, get 100 h.
  - Before, a failed input was silently dropped and the score re-weighted.
- **Calls with incomplete data are labelled** in the app ("⚠ Made with incomplete data: missing VIX…"), in the notification and in the AI write-up.
- **A call is refused when there isn't enough to go on:** no fresh gold price, or under 50% of the model's weight usable. The scheduled run alerts "call failed" and retries on the next run (15 min). A manual run publishes the failure as an alert instead of crashing.
  - **Behaviour change:** before, such calls were made from whatever was left.
- **Expected range:** flags a volatility index (GVZ) more than 4 days old (`vol_stale`, `gvz_date`).
- **Grading:** records `bar_coverage` (15-minute bars present vs expected) and flags `thin` sessions under 70%, e.g. holidays, early closes or data gaps. They're still graded, and the result alert says so.
- **Pipeline status (`state.pipeline`, kept in `data/pipeline.json`):** last attempt, last finished run and its duration, last AI pass, last call made, the last error and where it happened, and which market downloads failed or are old this run.
  - The Record tab has a new System status card.
  - The page shows a banner when the published data is older than 45 minutes (7 h on Saturdays), so an old call never looks current.
- **Tests:** `tests/test_quality.py`, 12 tests. **56 Python tests in total**; they pass with the network blocked.

## 2026-11-29 — Audit step 3: one session definition, chronology tests

Finding S3 and the M6 leakage checks in AUDIT_REPORT.md.

- **`sessions.py` is the single definition of every session:**
  - window, due time, deadline, nominal hours and minimum hourly bars;
  - the information cut-off (`last_close_day`);
  - hourly slicing.
  - `engine`, `backtest` and `ranges` all use it now. Before, they each had their own copy.
- **Backtest change:** overnight and Asia now include **Sunday-evening sessions**, using Friday's close, as the live app always has.
  - Overnight drops from 61.8% to 60.2% and Asia from 61.8% to 59.2%.
  - On Sunday evenings alone the models were below always-bullish: overnight 53.0% vs 61.5%, Asia 47.1% vs 50.0%.
  - `model_stats.json` now has `by_evening` for both.
- **Sunday-evening overnight and Asia calls report their Sunday-only backtest record,** with a "no edge on Sunday evenings" note in the app and the notification.
  - The lean and score are unchanged; model v1 stays frozen and its fingerprint is the same.
  - **Behaviour change:** the percentage shown on Sunday-evening calls drops to about 47–53%.
- **Refactors:** `backtest.known_close` and `backtest.overnight_move` were pulled out so they can be tested; `ranges.walk_forward_hits` added.
- **Tests:** `tests/test_sessions.py` (16 tests: windows, session days, DST 2024–2027, hourly slicing, no look-ahead in the NY overnight input, daily cut-off, GVZ timing, range walk-forward) and `tests/test_vault.py` (6 tests: round trip, unique salt/IV, wrong password, tampered ciphertext/tag/IV/salt, malformed input, and the Android fixture format). Plus the Sunday-evening tests. **44 Python tests in total.** Planted look-ahead bugs make them fail.

## 2026-11-29 — Audit step 2: honest reporting

Findings M1–M4 and G2 in AUDIT_REPORT.md.

- **Backtest numbers are labelled in-sample** everywhere they appear:
  - the app's badges and the "Backtest (in-sample)" panel;
  - call notifications ("58% in backtest (in-sample)");
  - the AI write-up prompt, which is now told never to call the hit rate a probability or confidence;
  - the widget and notification fallback text on the phone, from the next APK.
- **`model_stats.json` (backtest section D) now includes:**
  - Wilson intervals;
  - a moving-block bootstrap interval;
  - always bullish, always bearish and previous-session baselines, all on the **same sessions** the model called (`always_bullish` used to be over all sessions; at most ~1 point different);
  - coverage and flat share;
  - a `selection` note;
  - `post_freeze`: sessions after the 2026-11-29 freeze, re-scored monthly as a clean out-of-sample check.
- **Live stats split directional from neutral.**
  - `store.stats()` top-level numbers are now directional only. Neutral calls are reported under `neutral` with their own rule.
  - The weekly recap does the same.
  - The Record tab shows flats, the Wilson range and a small-sample warning. Its rings stay grey until there are 30 calls.
- **Research record:**
  - the candidate-search scripts are now in `research/`, sanitised (no personal paths or secrets);
  - `research/CANDIDATES.md` logs ~40 candidates and what was kept;
  - `RESEARCH_METHODOLOGY.md` added.
- **Tests:** `tests/test_reporting.py`, 8 more (22 Python tests in total).
- **Fix:** the AI prompt described NY as 08:20–17:00; it now says 08:00–17:00.

## 2026-11-29 — Audit step 1: protect the live record

Findings G1, G3, S1 and M1 in AUDIT_REPORT.md.

- **Calls are append-only** (`store.record_call`).
  - Each kind and day has one *official* call: the first one made at or after its due time (`engine.DUE`: NY 07:35, overnight and Asia 17:30, Sunday 17:15 ET). Only the official call is graded.
  - A call made before its due time is a *preview*. When the official call is made, the preview moves to the new `call_versions` table.
  - A Run tap after the official call is stored in `call_versions` as a *re-run*. It is shown next to the official call, marked "not graded", and never replaces it.
  - Previously, `INSERT OR REPLACE` let a manual run silently overwrite a published call.
- **Every call records `payload.meta`:**
  - official / preview;
  - trigger (schedule, manual or catch-up);
  - due time, deadline and creation time;
  - a delayed flag and the delay in minutes;
  - model version and fingerprint;
  - grading version;
  - a fingerprint of what the call said (`store.unchanged()` detects any later change to the lean, score, votes or range).
- **Model frozen as v1** (`engine.MODEL_VERSION`, `MODEL_FINGERPRINT`). A test fails if the weights or thresholds change without a version bump.
- **Grading rule v1 is written down** (`store.GRADING`, `store.outcome`). The rule itself is unchanged.
  - Each graded call now stores `payload.grade`: the rule version, bands, reference and end prices with their timestamps, the move, the result and the delayed flag.
  - A preview that was never replaced is marked `unofficial` and not graded.
- **NY window is now 08:00–17:00 ET**, the same window the backtest measured. It was 08:20–17:00, which in practice graded from the 08:30 bar.
  - `ranges.HOURS["ny"]` is now 9 h, to match.
  - The live "London" read now ends at 08:00.
  - **Behaviour change:** NY calls graded from now on start at 08:00. No NY call had been graded yet, so no history is affected.
- **Tests:** `tests/test_live_record.py` (14 tests, standard library `unittest`), plus a new `tests.yml` workflow.
- **Migration:** none needed. `call_versions` is created automatically. Rows saved before this change have no `meta`; they count as official if they were made at or after their due time, otherwise as previews.
