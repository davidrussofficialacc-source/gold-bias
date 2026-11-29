# Changelog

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
