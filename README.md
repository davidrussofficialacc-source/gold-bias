# Gold Bias

A personal pre-session bias tool for gold (COMEX GC). It runs on your PC and shows a dashboard at http://127.0.0.1:8077.

## Start it

1. In `.env`, paste a free Google Gemini key (from https://aistudio.google.com/apikey) after `GEMINI_API_KEY=`.
   A Claude key (`ANTHROPIC_API_KEY`) also works if your Anthropic account has credit; Gemini is used first when both are set.
   Without a key everything still works; news is scored by keywords and the write-ups are plain.
2. Double-click `start.bat` (or run `python server.py`). Keep the window open, because calls are only made while it runs.

First time on a new PC: `pip install -r requirements.txt`.

## Phone app (free, runs on GitHub; PC can be off)

GitHub Actions runs `cloud_run.py` every 15 minutes (`.github/workflows/gold-bias.yml`). Each run makes any call that's due, grades finished ones, and publishes the page to GitHub Pages. The data on the page is **encrypted with your `APP_PASSWORD`** and decrypted on the phone, so the public site shows nothing readable. Public repositories get Actions and Pages free.

- Keys live in the repository's secrets (`GEMINI_API_KEY`, `APP_PASSWORD`), never in the code.
- On the phone, open the Pages link, enter the password once, then use "Add to Home Screen".
- The "Run … ↗" buttons open the workflow on GitHub; tap **Run workflow** and pick a task.
- On-time runs: a free Cloudflare Worker (`trigger/`) starts the workflow on the dot every quarter hour, so the NY call lands at 07:45 ET, overnight at 17:30 ET and the Sunday gap at 10:00 ET. GitHub's own schedule (hourly) is only a backup, since it can run 5-20 minutes late. Deploy or update the worker with `npx wrangler deploy` in `trigger/`; it needs the secret `GH_TOKEN` (a fine-grained GitHub token with Actions read/write on this repo only).

## What it does

| Call | Made at (ET) | Graded over |
|---|---|---|
| New York session | 07:45 Mon–Fri | 08:00 → 17:00 |
| Overnight (Asia + London) | 17:30 Sun–Thu | 18:00 → 08:00 next day |
| Sunday reopen gap | 10:00 Sunday | Friday's close → Sunday 19:00 |
| Now (live) | every 90 s | not graded |

If the app was off at those times, it makes the call as soon as it starts (graded from that moment).
The Re-run buttons remake a call on demand.

**How a call is built:** each factor casts a vote from −1 (bearish for gold) to +1 (bullish), and the weighted average is the lean (above +0.12 bullish, below −0.12 bearish):

- US dollar (DXY), 10-year yield, real yields (TIP ETF), VIX, S&P futures
- Gold's trend (20/50-day averages), 5-day momentum, silver confirmation
- Overnight move into the New York open
- Options pin: max pain from GLD options
- News: the AI (Gemini or Claude) reads the last day's headlines and scores them; it also previews each US data release

The AI then writes the explanation, but it can't change the call, so the track record measures the model.

**Grading:** a directional call wins if gold moved its way by more than 0.10%. Moves under 0.10% count as flat. A neutral call wins if gold moved less than 0.40%.

**Expected range:** NY, overnight and Asia calls also show how far gold is likely to move (not which way): ± k × price × GVZ (CBOE gold volatility) scaled to the session's length, with k re-fitted from the last 60 sessions of that kind so about 7 in 10 close inside (`ranges.py`). Walk-forward testing over 2 years: NY 69.5%, overnight 69.7%, Asia 68.0%. Each graded call records whether it stayed inside. On days with a CPI, jobs or Fed release inside the session the range is widened ×1.5: tested on the official BLS / Fed dates (2024-2026, 65 NY sessions), moves were ~45% bigger and only 60% closed inside the normal range. Direction accuracy on those days (54.5%, n=55) wasn't clearly different from other days (58.3%), so calls aren't changed; the live research log keeps checking. A Sunday-morning "week recap" alert sums up the past week. A London-session call was tested too (2026-11-29) and dropped: nothing beat "always bullish" in both halves.

**Signing key backup:** `python backup_key.py backup` writes `D:\gold-bias-backup\gold-bias-keys.backup` (the Android signing key plus `.env`, encrypted with `APP_PASSWORD`). Keep a copy off this PC; `python backup_key.py restore <file>` puts it back.

**Options levels** (call wall, put wall, gamma flip, max pain, expected move) come from free, delayed GLD options, scaled to GC prices. They're a rough map, not real-time COMEX options data. "Copy TradingView levels script" puts a Pine script on your clipboard that draws them (on GC1!, MGC1! or spot XAUUSD, which it shifts automatically), along with session shading, each session's opening price and flat zone, and the current calls.

## Data sources (all free)

Yahoo Finance prices and GLD options (via `yfinance`); the official US Treasury daily real yield curve (the 10-year real yield vote, falling back to the TIP ETF before Treasury publishes the day's figure); CFTC Commitments of Traders for hedge-fund positioning (shown as context only, since it showed no predictive value in backtests); the ForexFactory weekly calendar JSON; and Google News RSS, FXStreet, Investing.com and Mining.com feeds. None needs a key.

Run `python backtest.py` to retest the model. It compares the app's weights (`PROFILES` in `engine.py`) with the original ones and with simply calling bullish every time.

## Cost

**Gemini free tier:** costs nothing. The app makes only a handful of requests a day, which should stay well inside the free limits. If a model hits its limit, the app tries `gemini-3.8-flash`, then `gemini-3.6-flash`. On the free tier, Google may use the prompts (headlines and market numbers) to improve its products.

**Claude:** with the default `claude-opus-5-5`, each scheduled call is two requests, roughly 5–10 cents, so about $0.20–0.30 per weekday. Set `CLAUDE_MODEL=claude-sonnet-5-5` in `.env` to halve that.

Personal research tool, not financial advice.
