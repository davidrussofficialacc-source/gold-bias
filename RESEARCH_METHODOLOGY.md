# Research methodology

How the Gold Bias models were built and how they are evaluated, including what is **not** clean about it.
Last updated 2026-11-29, when model v1 was frozen.

## 1. Data stages

| Stage | Data | Purpose | Status |
|---|---|---|---|
| Development | Hourly GC=F, Jul 2024 → 2026-11-29 (Yahoo keeps ~730 days); daily data since 2010 for proxies | Explore factors, build candidates, debug | Used heavily |
| Validation | **Not separate.** The "both halves" check ran inside the development window | Compare candidates | Same data as development |
| Historical holdout | **None.** Every available hourly session was used to choose the models | — | **Contaminated** |
| Post-freeze replay | Hourly sessions *after* 2026-11-29, re-scored monthly by `retest.yml` (`model_stats.json → post_freeze`) | Out-of-sample check of frozen v1 | Clean; empty today, grows ~20 sessions/month per type |
| Live record | Official calls only (`store.record_call`), graded by rule v1 | The real test | Clean; started 2026-11-29 |

Why no historical holdout can be made: free hourly gold data only goes back ~2 years, and all of it was looked at
during development. Daily data reaches back further, but it can't reproduce intraday session windows. So the only
honest tests are the two forward-looking ones in the table.

## 2. How the v1 models were chosen

See `research/CANDIDATES.md`: about 40 models and screens across five session types, with the scripts that ran them.
- **Rule:** keep a model only if it beats "always bullish" in both halves of the window.
- Several design choices were tuned on the same data: the overnight drift size, the Sunday cut-off time, the range window, and the event-day ×1.5.
- **Expected effect:** the in-sample hit rates are optimistic, by an unknown amount. The app labels them "in-sample".

## 3. Session definitions (ET, `zoneinfo America/New_York`, DST-aware)

| Call | Due (official call) | Session | Reference price | End price |
|---|---|---|---|---|
| New York | 07:35 | 08:00 → 17:00 | open of the first 15m bar at/after max(08:00, call time) | close of the last 15m bar before 17:00 |
| Overnight | 17:30 | 18:00 → 08:00 next day | as above, from 18:00 | before 08:00 |
| Asia | 17:30 | 18:00 → 02:00 | as above, from 18:00 | before 02:00 |
| Sunday gap | 17:15 Sun (10:00 preview) | Fri 17:00 → Sun 19:00 | last price before Fri 17:00 | before Sun 19:00 |

- **One definition:** `sessions.py` defines every window, used by live calls and grading (via `engine`), the backtest datasets and the range model (`sessions.hourly_slice`).
- **Backtest:** uses the same windows on hourly bars, from the first bar's open (which must be at the session start) to the last bar's close.
- **Information cut-off:** the latest daily close a call may use is set by `sessions.last_close_day`: the previous day for the 07:35 NY call, the same day for 17:30 calls, and Friday for Sunday evenings.
- **Tests:** `tests/test_sessions.py` checks the windows; that no session spans a DST switch (2024–2027); and that the backtest and range inputs never use bars or closes from after the call. Planted look-ahead bugs make them fail.
- **Before 2026-11-29:** live NY started at 08:20, which in practice graded from the 08:30 bar. On 48 days of 15m data that disagreed in direction with the 08:00 definition on 10% of days. Now aligned.
- **Holidays (`trading_calendar.py`, since 2026-11-29):**
  - No call is made for a session whose exchange trade date is closed (New Year's Day, Good Friday, Christmas).
  - Short sessions (US holidays, the days around Thanksgiving and Christmas) are still called, labelled, and flagged as thin when graded.
  - The calendar was checked against ~2 years of hourly data: all 5 closures matched; short days had fewer bars or stopped early, apart from two holiday Mondays missing from Yahoo's data.

## 4. Grading (rule v1, `store.GRADING`, `store.outcome`)

- **Directional (bullish / bearish):**
  - Flat if |move| < 0.10%; flat calls are excluded from the hit rate, but their count is always shown.
  - Otherwise a win when gold moved the called way. Exactly 0.10% counts as a move.
- **Neutral:**
  - A win if |move| < 0.40%.
  - Reported **separately** from directional calls, never mixed into one percentage.
- **Records:** every graded call stores the rule version, bands, reference and end prices **with timestamps**, and a delayed flag.
- **Append-only:** one official call per session; previews and re-runs are archived and never graded.
- **Changing the rule:** a future rule change becomes v2. It is applied only to calls made under v2; old grades are not rewritten.

## 5. Metrics and baselines

- For each model, on the sessions where it made a directional call that moved:
  - the hit rate and its sample size;
  - **always bullish** and **always bearish** on the *same* sessions;
  - **"same direction as the previous session of this kind"** on the same sessions.
- Also reported:
  - **coverage:** the share of sessions where it makes a call at all (otherwise it says neutral);
  - **flat share:** the share of calls that ended flat.

In-sample results from the 2026-11-29 run:

| Model | Hit (n) | Wilson 95% | Block bootstrap 95% | Bullish / bearish / prev. session (same sessions) | Coverage | Flat |
|---|---|---|---|---|---|---|
| NY | 57.8% (415) | 53.0–62.5% | 53.7–61.7% | 52.8 / 47.2 / 49.8% | 78% | 12% |
| Overnight | 60.2% (422) | 55.5–64.8% | 55.9–64.7% | 58.5 / 41.5 / 48.6% | 83% | 12% |
| Asia | 59.2% (377) | 54.1–64.0% | 53.6–65.0% | 51.7 / 48.3 / 49.2% | 73% | 13% |
| Sunday | 70.5% (61) | 58.1–80.5% | 59.0–82.0% | 49.2 / 50.8 / **68.3%** | 87% | 15% |

Overnight and Asia include **Sunday-evening sessions** since step 3 (2026-11-29). The live app had always called these sessions, but the backtest left them out. Including them lowered overnight from 61.8% to 60.2% and Asia from 61.8% to 59.2%. Split by evening:

| | Sunday evenings | Always bullish, same Sunday sessions | Mon–Thu evenings |
|---|---|---|---|
| Overnight | 53.0% (83) | **61.5%** | 62.0% (339) |
| Asia | 47.1% (70) | **50.0%** | 61.9% (307) |

**On Sunday evenings neither model beat always-bullish.**
- The models stay frozen, so the calls themselves are unchanged.
- Sunday-evening calls now report this Sunday-only record in the app and the notification, with a "no edge on Sunday evenings" note (`engine.rate`, `tested.subset = "sunday_evening"`).
- The Monday–Thursday models were chosen on data that excluded Sunday evenings, so the Sunday numbers are an honest (if small) out-of-selection check. They don't look good.

What stands out:
- **Overnight's** edge over always-bullish on the same sessions is now **under 2 points** (60.2% vs 58.5%). Its interval easily includes always-bullish.
- **Asia's** recent half is a tie with always-bullish (51.0% vs 50.5%). All of its edge is in the earlier half.
- **Sunday gap** barely beats the naive "same direction as last weekend" (70.5% vs 68.3%) on 61 weekends.
- **NY's** first half only tied always-bullish (56.5% vs 56.5%).

## 6. Statistical uncertainty

- **Wilson intervals** for every hit rate, assuming independent sessions.
- **Moving-block bootstrap** (blocks of 10 consecutive calls, 2,000 resamples, fixed seed) to see whether runs of similar market days make uncertainty wider. It came out within about ±1 point of Wilson, so dependence doesn't hide much extra uncertainty here.
- Neither method accounts for **selection bias** (section 2), which is the larger problem.
- **No significance claims are made.**

**How many live calls are needed.** To tell a true 58% apart from always-bullish's ~52% (a 6-point gap) with the usual 95% / 80% power takes about **550 directional calls** of that type. NY has ~250 sessions a year, but after neutral and flat sessions only ~170 directional calls a year get graded, so that's about **3 years**. Smaller gaps take longer. The live record will **not** be conclusive soon. Early live numbers should be read as "is it wildly off?", not as proof.

## 7. Expected range

- **Formula:** half-width = k × price × GVZ/100 × √(hours / (252×23)). k is the 70th percentile of |move| / unit from the previous 60 sessions of the same kind. GVZ is the prior close.
- **Walk-forward coverage** (k fitted only on earlier sessions): NY 69.5%, overnight 69.7%, Asia 68.0% (target 70%).
- **Choices tuned on the same data:** the method, the 60-session window and the event ×1.5 were all chosen in-sample, so the coverage figures are mildly optimistic too.
- **Width is reported with coverage** (±points and % of price), so a range can't look good just by being wide.

## 8. Known limitations

1. **Yahoo data quality:** delayed and occasionally revised. Hourly history is limited to ~730 days.
2. **Treasury real-yield timing:** the backtest uses day *d*'s official figure for the 17:30 overnight call. Whether it is always published by 17:30 is unverified (AUDIT_REPORT M6). Live falls back to the TIP ETF when it isn't.
3. **Live vs backtest trend vote:** live compares the current price with the moving averages; the backtest uses the prior close.
4. **News factor:** carries a small hand-set weight and is untested (no free headline history).
5. **Holidays:** closed days are skipped since 2026-11-29. Short sessions stay in the backtest and live record (flagged), and exact early-close times aren't modelled.
6. **Missing inputs** are still dropped and the score re-weighted over the rest, as in the backtest. Since step 4 this is recorded per call (`payload.inputs`) and shown; a call is refused below 50% of the model's weight. The backtest has no equivalent of missing live data.

## 9. Model-change policy

1. v1 is frozen. A unit test fails if `PROFILES`, `LEAN_THRESHOLD` or `STRONG` change without bumping `MODEL_VERSION`.
2. A candidate v2 may only be developed on data **up to its own cutoff date**. It is judged on sessions after that cutoff, which nobody may look at while developing it, and against v1 on the same sessions.
3. Decide **in advance** when results will be looked at, e.g. after 100 graded directional calls per type. No changes in reaction to short streaks.
4. Grading-rule changes create a new rule version. Past grades stay as they were.
5. Every change is logged in `CHANGELOG.md` and, for research, `research/CANDIDATES.md`.
