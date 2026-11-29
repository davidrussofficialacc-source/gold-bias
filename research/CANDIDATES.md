# Candidate log (development, before the v1 freeze on 2026-11-29)

All of this was explored on the **same** data: ~2 years of Yahoo hourly GC=F (Jul 2024 – Nov 2026), plus daily
history back to 2010 for a few proxies. Nothing here is out-of-sample. That is the reason the app labels its
backtest numbers "in-sample". The scripts in this folder reproduce each search. They download fresh data, so
re-runs drift slightly as the 730-day window moves.

**Selection rule** (declared before each search): keep a model only if it beats "always bullish" in **both**
halves of the window. The rule lowers the chance of a lucky pick but doesn't remove it. Picking the best of
many candidates still inflates the winner's numbers.

## Count

| Session | Candidates / screens tried | Kept | Script |
|---|---|---|---|
| New York | original all-factor weights; overnight only; overnight + trend; overnight×2 + trend; ~9 single-factor screens (overnight, Asia and London moves, trend, dollar, 10y, silver, previous NY session) | **overnight + trend** | `candidates.py`, `ny_asia.py` |
| Overnight | original weights; dollar/10y/real reversed; that + drift 0.5 / 1.0 / 1.5 (drift tuned on one half, checked on the other) | **reversed macro + drift 1.0** | `candidates.py`, `walkforward.py` |
| Asia | ~8 single-factor screens (dollar, 10y, real yields, trend, momentum, VIX, stocks, silver) + a few combinations | **reversed macro + VIX + stocks** | `ny_asia.py`, `asia_models.py` |
| Sunday gap | hand weights; Friday close; trend; Friday + trend; Friday reversed; Bitcoin; gold tokens (PAXG, XAUT) at several cut-off times | **gold tokens at 17:15** | `sunday_explore.py`, `paxg_test.py`, `paxg_long.py`, `sunday_size.py` |
| London (02:00–08:00) | 9 (Asia continuation/reversal, macro normal/reversed, ± drift, trend, combinations) | **none** (none beat always-bullish 56% in both halves; best 56.4%) | `london_test.py` |
| Expected range | GVZ-scaled vs fixed %; fitting window 60 / 120 / 250 / all sessions | **GVZ-scaled, last 60** | `range_test.py`, `range_wf.py` |
| Range on data days | widen on CPI, jobs or FOMC days: ×1.6 fitted on earlier days → 76% on later days; ×1.5 on all days | **×1.5** (in-sample choice) | `newsdays.py` |
| Direction on data days | event vs other days, NY | no change (54.5% vs 58.3%, within noise) | `newsdays.py` |
| After a range break | does the move continue? | informational alert only (continues ~50%) | `breaks.py` |

**Roughly 40 models and screens in total.** The exact count depends on how screens are counted; the order of
magnitude is what matters.

## Changes made after seeing results (all before the freeze)

- NY: the dollar, yields, VIX, stocks, momentum and silver votes were dropped after they failed the both-halves test.
- Overnight: the gold-day vote was dropped, the macro votes were flipped (reversal), and a drift term was added and sized.
- Weekend live read: switched to the overnight model.
- Sunday: switched from the hand weights to the gold tokens, with the final call moved to 17:15.
- Strong/weak threshold: STRONG = 0.5 (not tuned against results after it was set).
- Range: chose GVZ scaling and the 60-session window after comparing alternatives; chose ×1.5 for event days.

**Note on the overnight and Asia searches:** they were run on Monday–Thursday evening sessions only. The
dataset skipped Sunday evenings, which the app nevertheless calls live. Once Sunday evenings were added
(2026-11-29, after the freeze), the models did worse than always-bullish on them. See RESEARCH_METHODOLOGY.md §5.

## After the freeze

- v1 is fixed (`engine.MODEL_VERSION`, `MODEL_FINGERPRINT`; a test fails if the weights change).
- Any new candidate must be developed on data up to the freeze date only.
- Any change must ship as v2, with v1 kept for comparison. See `RESEARCH_METHODOLOGY.md`.
