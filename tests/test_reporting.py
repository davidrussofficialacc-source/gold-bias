"""Honest reporting: directional vs neutral split, Wilson intervals, same-session baselines, block bootstrap."""
import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import backtest as B  # noqa: E402
import store  # noqa: E402
from test_live_record import TempDB, at  # noqa: E402


class Wilson(unittest.TestCase):
    def test_known_values(self):
        lo, hi = store.wilson(58, 100)
        self.assertAlmostEqual(lo, 0.482, places=3)
        self.assertAlmostEqual(hi, 0.672, places=3)
        self.assertIsNone(store.wilson(0, 0))
        self.assertEqual(B.wilson(240, 415), [round(x, 4) for x in B.wilson(240, 415)])

    def test_zero_and_all_hits_stay_inside_0_1(self):
        lo, hi = store.wilson(0, 5)
        self.assertEqual(lo, 0.0)
        self.assertGreater(hi, 0.3)
        lo, hi = store.wilson(5, 5)
        self.assertEqual(hi, 1.0)


class LiveStatsSplit(TempDB):
    def grade(self, day, lean, result):
        _, row = self.record(at(day.year, day.month, day.day, 7, 45), lean=lean, score=0.3 if lean != "neutral" else 0.05, day=day)
        with store._conn() as c:
            c.execute("UPDATE calls SET result=? WHERE id=?", (result, row["id"]))

    def test_neutral_never_mixed_into_directional(self):
        d = dt.date(2020, 1, 6)
        self.grade(d, "bullish", "win")
        self.grade(d + dt.timedelta(days=1), "bearish", "loss")
        self.grade(d + dt.timedelta(days=2), "bullish", "flat")
        self.grade(d + dt.timedelta(days=3), "neutral", "win")
        self.grade(d + dt.timedelta(days=4), "neutral", "win")
        s = store.stats()["ny"]
        self.assertEqual((s["win"], s["loss"], s["flat"], s["calls"]), (1, 1, 1, 3))
        self.assertEqual(s["hit_rate"], 0.5)                    # 1 of 2 non-flat directional, not 3 of 4
        self.assertEqual(s["flat_share"], round(1 / 3, 3))
        self.assertEqual((s["neutral"]["n"], s["neutral"]["win"]), (2, 2))
        self.assertEqual(store.stats()["all"]["hit_rate"], 0.5)

    def test_week_summary_counts_neutral_apart(self):
        d = dt.date(2020, 1, 6)
        self.grade(d, "bullish", "win")
        self.grade(d + dt.timedelta(days=1), "neutral", "win")
        w = store.week_summary(d, d + dt.timedelta(days=6))
        self.assertEqual((w["win"], w["n"], w["neutral_win"], w["neutral_n"]), (1, 1, 1, 1))


class SameSessionBaselines(unittest.TestCase):
    def test_baselines_use_only_the_models_call_sessions(self):
        idx = pd.date_range("2025-01-01", periods=8, freq="D")
        r = pd.Series([0.01, 0.01, 0.01, 0.01, -0.01, -0.01, 0.0001, 0.01], index=idx)
        s = pd.Series([0.5, 0.5, 0.0, 0.0, -0.5, 0.5, 0.5, 0.0], index=idx)   # calls on days 0,1,4,5,6
        h = B.honest(s, r)
        # moved sessions with a call: days 0,1,4,5 -> returns +,+,-,-  => always bullish 50% there
        # (on ALL moved sessions it would be 5/7)
        self.assertEqual(h["always_bullish_same"], 0.5)
        self.assertEqual(h["always_bearish_same"], 0.5)
        self.assertEqual(h["directional_calls"], 5)
        self.assertEqual(h["coverage"], round(5 / 8, 4))
        self.assertEqual(h["flat_share_of_calls"], round(1 / 5, 4))          # day 6 moved < 0.1%
        b = B.bucket(s, r, 0, 9)
        self.assertEqual((b["n"], b["hit"]), (4, 0.75))                      # days 0,1,4 right; day 5 wrong

    def test_previous_session_benchmark(self):
        idx = pd.date_range("2025-01-01", periods=5, freq="D")
        r = pd.Series([0.01, 0.01, -0.01, -0.01, 0.01], index=idx)
        s = pd.Series([0.5] * 5, index=idx)
        # previous-session direction on days 1..4: +,+,-,- vs actual +,-,-,+ -> 2 of 4
        self.assertEqual(B.honest(s, r)["previous_session_same"], 0.5)


class SundayEveningRecord(unittest.TestCase):
    """Overnight/Asia calls for a Sunday evening report the Sunday-evening backtest, not the overall one;
    the call itself (lean, score) is untouched."""

    def setUp(self):
        import engine
        self.engine, self.saved = engine, engine.MODEL_STATS
        engine.MODEL_STATS = {"models": {"asia": {
            "strong": {"hit": 0.64, "n": 97}, "weak": {"hit": 0.58, "n": 280},
            "by_evening": {"sunday": {"hit": 0.471, "n": 70, "always_bullish_same": 0.5},
                           "weekday": {"hit": 0.619, "n": 307}}}}}

    def tearDown(self):
        self.engine.MODEL_STATS = self.saved

    def test_sunday_uses_sunday_numbers(self):
        c = {"score": 0.6, "lean": "bullish", "confidence": 1.0}
        sun = self.engine.rate(c, "asia", day=dt.date(2026, 11, 29))
        tue = self.engine.rate(c, "asia", day=dt.date(2026, 12, 1))
        self.assertEqual((sun["tested"]["hit"], sun["tested"]["n"], sun["tested"]["subset"]), (0.471, 70, "sunday_evening"))
        self.assertEqual(sun["tested"]["always_bullish"], 0.5)
        self.assertEqual((tue["tested"]["hit"], tue["tested"]["subset"]), (0.64, None))
        self.assertEqual((sun["lean"], sun["score"], sun["grade"]), ("bullish", 0.6, "strong"))   # call unchanged

    def test_ny_and_sunday_gap_unaffected(self):
        c = {"score": 0.3, "lean": "bullish", "confidence": 1.0}
        self.assertIsNone(self.engine.rate(c, "ny", day=dt.date(2026, 11, 29))["tested"])     # no ny stats here
        self.assertIsNone(self.engine.rate({**c, "lean": "neutral"}, "asia", day=dt.date(2026, 11, 29))["tested"])


class BlockBootstrap(unittest.TestCase):
    def test_reproducible_and_brackets_the_rate(self):
        hits = (np.random.default_rng(7).random(120) < 0.6).astype(float)
        a, b = B.block_ci(hits), B.block_ci(hits)
        self.assertEqual(a, b)                                               # fixed seed
        self.assertLess(a[0], hits.mean())
        self.assertGreater(a[1], hits.mean())
        self.assertIsNone(B.block_ci(hits[:15]))                             # too few for blocks of 10

    def test_streaky_data_gives_a_wider_interval(self):
        streaky = np.array(([1.0] * 10 + [0.0] * 10) * 10)
        shuffled = np.random.default_rng(1).permutation(streaky)
        w = lambda ci: ci[1] - ci[0]
        self.assertGreater(w(B.block_ci(streaky)), w(B.block_ci(shuffled)))


if __name__ == "__main__":
    unittest.main()
