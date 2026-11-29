# Testing

## Commands

| What | Command | Where it runs |
|---|---|---|
| Python unit tests (105) | `python -m unittest discover -s tests -v` | locally and in `.github/workflows/tests.yml` on every push to Python or test files |
| Worker auth tests (5) | `cd trigger && node --test` | locally and in `tests.yml` |
| Android unit tests (11) | `gradle testReleaseUnitTest` in `android/` | CI only (`android.yml`); Gradle isn't installed locally |
| Android emulator smoke test | `android/smoke.sh` | CI only (`android.yml`, API 34 emulator) |
| Backtest / re-test | `python backtest.py` | locally; monthly in `retest.yml` (writes `model_stats.json`) |

The Python and Node tests need no network and no secrets. Prices are faked, the database is a temp file, and a
run with all network connections blocked passes.

## What the tests cover

- **`tests/test_live_record.py`:**
  - grading rule v1 below, exactly at and above each band;
  - append-only calls (previews superseded, re-runs never replace the official call, legacy rows);
  - the delayed flag;
  - the call fingerprint (detects edits, survives grading);
  - grading details and timestamps;
  - unofficial previews not graded;
  - the frozen model fingerprint;
  - NY window alignment; DST.
- **`tests/test_reporting.py`:**
  - directional vs neutral split (live stats and weekly recap);
  - Wilson intervals;
  - same-session baselines (bullish, bearish, previous session), coverage and flat share;
  - block bootstrap (reproducible; wider for streaky data);
  - the Sunday-evening record used for Sunday-evening calls.
- **`tests/test_sessions.py`:**
  - session windows and days;
  - engine, ranges and backtest share one definition;
  - no session spans a DST switch (2024â€“2027); UTC shifts with DST;
  - hourly slicing (first bar, minimum bars, Friday evening);
  - no look-ahead in the NY overnight input, the daily close used, GVZ timing and the range walk-forward.
- **`tests/test_quality.py`:**
  - missing, stale and fallback inputs, and stale limits at the boundary;
  - optional inputs;
  - refusing with too little data or no fresh gold price;
  - Sunday tokens;
  - thin (holiday) sessions at grading;
  - stale GVZ.
- **`tests/test_vault.py`:**
  - round trip; fresh salt and IV;
  - wrong password; tampered ciphertext, tag, IV and salt;
  - malformed input; unsupported format or round count;
  - old 310k files still open;
  - the Android test fixture shares the format.
- **`trigger/auth.test.js`:**
  - valid signature; wrong key, task or signature; wrong length;
  - expired and future timestamps;
  - replay, cooldown, forgetting old signatures.
- **Android (`VaultTest`, `WidgetDataTest`):**
  - decrypting what Python publishes; wrong password;
  - alerts after the last seen one;
  - watchdog slots and schedule (New York time, no Saturday);
  - widget: which call to feature, text lines, extracting from the state.

## Checking that the tests catch real bugs

The old or broken behaviour was put back temporarily, and the tests had to fail. They did, every time:
- re-runs overwriting the official call;
- `<=` instead of `<` at the grading bands;
- the old 08:20 NY window;
- a weight change without a version bump;
- the NY call seeing the same day's close;
- the overnight input including the 08:00 bar;
- the range fitted on future sessions.

Separately, a new vault test found that `vault._key` captured the round count when the module loaded, while `encrypt` wrote the current value into the file; `encrypt` now passes it explicitly.

## Latest results (2026-11-29)

- Python 58/58 passed, locally (Python 3.14) and in CI (Python 3.12).
- Node 5/5 passed, locally (Node 24) and in CI.
- Android unit tests and the emulator smoke test passed in CI. Smoke checks: app runs, job and alarm scheduled, background check runs, widget registered, no crashes.

## Not tested / limitations

- **The live services end-to-end in CI.** Cloud runs, Cloudflare and GitHub Pages are checked by hand after changes, by triggering a real run and decrypting the published state. Not automatic.
- **The Worker's Durable Object code (`claimRun`).** Only its pure logic is unit-tested; the deployed behaviour was checked live once (200 / 409 / 429 / 401).
- **The web page UI.** It's checked visually in a local preview; there are no automated browser tests.
- **Android, still untested:** offline behaviour, reboot timing on a real phone, Doze and background limits, and the widget's look on a real launcher. The emulator only confirms the widget is registered.
- **Data providers.** Yahoo, Treasury, ForexFactory and the RSS feeds aren't contract-tested; schema changes would show up as missing inputs (`payload.inputs`) or failed calls.
- **No linter or type checker** is run.
