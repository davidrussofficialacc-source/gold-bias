# Roadmap

The complete list of improvements for Gold Bias, so the next steps never have to be rediscovered. Everything
is in one of four places:

- **Checkpoints:** decisions that need live data first. The app alerts you when each is reached.
- **Next:** ready to build whenever you want.
- **Later / only if a test passes:** depends on a checkpoint result.
- **Won't do:** with the reason.

Last reviewed 2026-11-30.

## Checkpoints (the app sends a "Checkpoint reached" alert for each)

These are fixed in advance so results are looked at on schedule, not after a lucky or unlucky streak
(RESEARCH_METHODOLOGY.md §9).

| Checkpoint | Trigger | Decision it unlocks |
|---|---|---|
| Live record judged, per call type | 15 graded directional calls | "On track / below / above test" status starts. Nothing changes in the model. |
| First real look | 50 graded directional calls of a type | Is live accuracy wildly off the backtest? If clearly below, consider pausing that call type. |
| Model review | 100 graded directional calls of a type | The only point where a v2 of that model may be proposed (developed on data up to its own cutoff, judged on later data). |
| Sunday evenings | 20 live Sunday-evening overnight + Asia calls | Keep calling Sunday evenings, or go neutral on them in v2 (the backtest showed no edge). |
| Options walls | 30 touched walls (forward test, NY) | Do walls hold more often than decoys? If yes, keep and use them; if not, drop them from the app and the TradingView script. |
| News factor | 30 graded calls with an AI news score | Does the call do better when news agrees? Keep, re-weight or drop the news vote (v2). |
| Big data days | 30 graded calls | Are calls worse when CPI, jobs or Fed releases land inside? If clearly so, flag or skip those sessions (v2). |
| Expected range | 50 graded sessions with a range | Is live coverage near 70%? If not, recalibrate k (its method is already walk-forward). |
| Monthly re-test | 1st of each month (automatic) | Updates the backtest and the "after the freeze" replay; alerts if a model slips. |

## Now (this round)

- Session replay: each graded brief shows its price path against the expected range and walls.
- Journal notes on each brief, encrypted, stored on the Worker.
- "Levels changed" reminder when the walls move enough to re-copy the TradingView script.
- More alerts: data release about to land, price touching an options wall (labelled untested), checkpoints reached.
- Phone notification channels per alert type, so any type can be muted in Android settings.

## Next (build whenever you want)

| Item | What it gives | Effort |
|---|---|---|
| App lock | Fingerprint / face to open the app on the phone (skipped for now, 2026-11-30) | Small (APK) |

Done 2026-11-30:
- corrupt-bar checks;
- monthly report;
- journal review (with followed / skipped tags);
- widget range and countdown;
- Keystore for the saved password;
- notes backup and auto-restore;
- export to a spreadsheet;
- your own price alerts.

Done 2026-12-02:
- last good options walls kept when Yahoo blanks the data;
- resolved errors shown as history;
- your time zone;
- terms explained;
- backup gold price cross-check (PAXG token).

## Later / only if a checkpoint says so

- **v2 models:** only through the model-change policy, and only at the 100-call review or a specific checkpoint above.
- **Wall-based alerts or features:** only if the walls checkpoint passes.
- **News or data-day handling:** only if those checkpoints show a real difference.
- **A silver (or other market) bias:** a separate research project with the same rules (pre-declared candidates, both-halves check, freeze, live record). Worth it only once gold's live record has reached at least the first real look.

## Won't do

- **Making the repository private** (decided 2026-11-30). Data, calls and notes are encrypted either way; private would only hide the code. It would cost 15-minute checks (the free private plan's 2,000 Actions minutes allow about every 30 minutes), carry a risk of runs stopping when minutes run out, and lose the GitHub Pages fallback. Rule that comes with staying public: run logs are public, so nothing about calls is ever printed there (`server.log` is silent in GitHub Actions; tested).

- **Automatic trading or order placement:** out of scope by design.
- **More factors or machine learning on the same 2 years of data:** with this sample size it would mostly fit noise.
- **Paid data feeds** (real COMEX options, tick data): the app stays at $0.
- **TradingView levels that update themselves:** TradingView scripts can't fetch outside data. The reminder plus a fresh paste is the workaround.

## Only you can do

- ~~Copy the encrypted signing-key backup off this PC~~: done 2026-11-30, emailed to yourself. Re-send it if you ever re-run `backup_key.py`.
- If the app password is short or personal, change it to a long random one or a 4+ word passphrase (SECURITY.md).
