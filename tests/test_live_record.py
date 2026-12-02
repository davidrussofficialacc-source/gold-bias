"""The live record: grading rule v1, append-only calls, delayed calls, frozen model, NY alignment.

    python -m unittest discover -s tests -v

No network: prices are faked, and the database is a temporary file.
"""
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import engine  # noqa: E402
import ranges  # noqa: E402
import store  # noqa: E402
from data import ET  # noqa: E402

MODEL = {"version": "v1", "fingerprint": "x", "frozen": True}


def at(y, m, d, h, mi=0):
    return dt.datetime(y, m, d, h, mi, tzinfo=ET)


def comb(lean="bullish", score=0.3):
    return {"lean": lean, "score": score, "confidence": 0.58, "grade": "weak"}


class TempDB(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._db, store.DB = store.DB, Path(self.tmp.name) / "t.db"
        self._price_at, self._bars, self._sbars = store.price_at, store.bar_count, store.session_bars
        self._bchk = store.backup_check
        store.bar_count = lambda *a: None                # no network in tests
        store.session_bars = lambda *a: None
        store.backup_check = lambda *a: None
        store.init()

    def tearDown(self):
        store.DB, store.price_at, store.bar_count, store.session_bars = self._db, self._price_at, self._bars, self._sbars
        store.backup_check = self._bchk
        self.tmp.cleanup()

    def record(self, created, lean="bullish", score=0.3, kind="ny", day=dt.date(2026, 12, 1), trigger="schedule"):
        start, end = engine.ny_window(day) if kind == "ny" else engine.overnight_window(day)
        payload = {"combined": comb(lean, score), "votes": [{"key": "trend", "value": 1.0}],
                   "range": {"half": 40.0, "lo": 1, "hi": 2}}
        return store.record_call(kind, day, start, end, comb(lean, score), payload, created=created,
                                 due=engine.due_time(kind, day), deadline=engine.deadline(kind, day),
                                 trigger=trigger, model=MODEL)

    def versions(self):
        with store._conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM call_versions ORDER BY vid")]


class GradingRuleV1(unittest.TestCase):
    """Below, exactly at, and above each band."""

    def test_directional_flat_band(self):
        o = store.outcome
        self.assertEqual(o("bullish", 0.00099), "flat")
        self.assertEqual(o("bullish", -0.00099), "flat")
        self.assertEqual(o("bullish", 0.001), "win")          # exactly at the band counts as a move
        self.assertEqual(o("bullish", -0.001), "loss")
        self.assertEqual(o("bullish", 0.0011), "win")
        self.assertEqual(o("bearish", -0.0011), "win")
        self.assertEqual(o("bearish", 0.0011), "loss")
        self.assertEqual(o("bearish", 0.0), "flat")

    def test_neutral_band(self):
        o = store.outcome
        self.assertEqual(o("neutral", 0.00399), "win")
        self.assertEqual(o("neutral", -0.00399), "win")
        self.assertEqual(o("neutral", 0.004), "loss")
        self.assertEqual(o("neutral", -0.0041), "loss")

    def test_rules_are_versioned(self):
        self.assertEqual(store.GRADING["version"], 1)
        self.assertEqual((store.GRADING["flat_band"], store.GRADING["neutral_band"]), (0.001, 0.004))


class AppendOnlyRecord(TempDB):
    def test_preview_is_superseded_and_archived(self):
        s1, p = self.record(at(2026, 12, 1, 6, 0), lean="bearish", trigger="manual")       # before 07:35
        self.assertEqual(s1, "preview")
        self.assertFalse(p["payload"]["meta"]["official"])
        s2, o = self.record(at(2026, 12, 1, 7, 45), lean="bullish")
        self.assertEqual(s2, "official")
        self.assertEqual(store.get("ny", dt.date(2026, 12, 1))["lean"], "bullish")
        v = self.versions()
        self.assertEqual(len(v), 1)
        self.assertEqual(v[0]["lean"], "bearish")
        self.assertIn("superseded by the official", v[0]["reason"])

    def test_rerun_never_replaces_the_official_call(self):
        self.record(at(2026, 12, 1, 7, 45), lean="bullish", score=0.3)
        before = store.get("ny", dt.date(2026, 12, 1))
        s, r = self.record(at(2026, 12, 1, 10, 15), lean="bearish", score=-0.4, trigger="manual")
        self.assertEqual(s, "rerun")
        after = store.get("ny", dt.date(2026, 12, 1))
        self.assertEqual((after["id"], after["lean"], after["score"], after["created"]),
                         (before["id"], before["lean"], before["score"], before["created"]))
        self.assertEqual(store.latest_rerun("ny")["lean"], "bearish")
        self.assertEqual(len(self.versions()), 1)

    def test_legacy_rows_without_meta(self):
        # A row saved by the old code before its due time is a preview and gets replaced ...
        d = dt.date(2026, 12, 1)
        start, end = engine.ny_window(d)
        with store._conn() as c:
            c.execute("""INSERT INTO calls (kind, day, created, start, "end", lean, score, confidence, payload)
                         VALUES ('ny', ?, ?, ?, ?, 'bearish', -0.2, 0.5, ?)""",
                      (d.isoformat(), at(2026, 12, 1, 0, 48).isoformat(), start.isoformat(), end.isoformat(),
                       json.dumps({"combined": comb("bearish", -0.2)})))
        s, _ = self.record(at(2026, 12, 1, 7, 45))
        self.assertEqual(s, "official")
        # ... while an old row made after its due time counts as official and is kept.
        d2 = dt.date(2026, 12, 2)
        with store._conn() as c:
            c.execute("""INSERT INTO calls (kind, day, created, start, "end", lean, score, confidence, payload)
                         VALUES ('ny', ?, ?, ?, ?, 'bearish', -0.2, 0.5, ?)""",
                      (d2.isoformat(), at(2026, 12, 2, 7, 46).isoformat(), *[x.isoformat() for x in engine.ny_window(d2)],
                       json.dumps({"combined": comb("bearish", -0.2)})))
        s2, _ = self.record(at(2026, 12, 2, 9, 0), day=d2)
        self.assertEqual(s2, "rerun")
        self.assertEqual(store.get("ny", d2)["lean"], "bearish")

    def test_delayed_flag(self):
        _, on_time = self.record(at(2026, 12, 1, 7, 45))
        self.assertFalse(on_time["payload"]["meta"]["delayed"])
        _, late = self.record(at(2026, 12, 2, 8, 10), day=dt.date(2026, 12, 2), trigger="catch-up")
        m = late["payload"]["meta"]
        self.assertTrue(m["delayed"])
        self.assertEqual(m["delay_min"], 35.0)
        self.assertEqual(m["trigger"], "catch-up")

    def test_fingerprint_survives_grading_but_not_edits(self):
        _, row = self.record(at(2026, 12, 1, 7, 45))
        self.assertTrue(store.unchanged(row))
        row["payload"]["range"].update(inside=True, moved=12.0)       # grading adds these: still unchanged
        row["payload"]["writeup"] = {"headline": "AI text added later"}
        self.assertTrue(store.unchanged(row))
        row["lean"] = "bearish"                                          # rewriting the call is detected
        self.assertFalse(store.unchanged(row))


class GradePending(TempDB):
    def fake_prices(self, ref, fin):
        def price_at(ticker, when, side="after"):
            return (ref, when) if side == "after" else (fin, when - dt.timedelta(minutes=15))
        store.price_at = price_at

    def test_official_call_graded_with_details(self):
        d = dt.date(2020, 1, 2)                                          # long ago: the window is over
        self.record(at(2020, 1, 2, 7, 45), day=d)
        self.fake_prices(2000.0, 2010.0)
        self.assertEqual(store.grade_pending(), 1)
        row = store.get("ny", d)
        self.assertEqual(row["result"], "win")
        g = row["payload"]["grade"]
        self.assertEqual(g["version"], 1)
        self.assertEqual((g["ref_price"], g["end_price"]), (2000.0, 2010.0))
        self.assertEqual(g["ref_time"], at(2020, 1, 2, 8, 0).isoformat())   # graded from the 08:00 start
        self.assertFalse(g["delayed"])
        self.assertTrue(row["payload"]["range"]["inside"])                  # +10 within ±40
        self.assertTrue(store.unchanged(row))

    def test_preview_left_over_is_not_graded(self):
        d = dt.date(2020, 1, 3)
        self.record(at(2020, 1, 3, 6, 0), day=d, trigger="manual")          # preview, never replaced
        self.fake_prices(2000.0, 2010.0)
        store.grade_pending()
        self.assertEqual(store.get("ny", d)["result"], "unofficial")
        s = store.stats()["ny"]
        self.assertEqual((s["win"], s["loss"], s["flat"], s["hit_rate"], s["neutral"]["n"]), (0, 0, 0, None, 0))


class FrozenModelAndSessions(unittest.TestCase):
    def test_model_v1_is_frozen(self):
        self.assertEqual(engine.model_fingerprint(), engine.MODEL_FINGERPRINT,
                         "PROFILES / thresholds changed: bump engine.MODEL_VERSION and MODEL_FINGERPRINT on purpose")

    def test_ny_window_matches_backtest_and_range_hours(self):
        s, e = engine.ny_window(dt.date(2026, 12, 1))
        self.assertEqual((s.hour, s.minute, e.hour, e.minute), (8, 0, 17, 0))
        self.assertEqual((e - s).total_seconds() / 3600, ranges.HOURS["ny"])
        for k, f in (("overnight", engine.overnight_window), ("asia", engine.asia_window)):
            s, e = f(dt.date(2026, 12, 1))
            self.assertEqual((e - s).total_seconds() / 3600, ranges.HOURS[k])

    def test_dst_keeps_eastern_clock_times(self):
        # 2026: DST starts Mar 8, ends Nov 1. NY opens 08:00 ET either way; UTC moves by an hour.
        summer, winter = engine.ny_window(dt.date(2026, 7, 1))[0], engine.ny_window(dt.date(2026, 12, 1))[0]
        self.assertEqual(summer.astimezone(dt.timezone.utc).hour, 12)
        self.assertEqual(winter.astimezone(dt.timezone.utc).hour, 13)
        # Overnight across the fall-back night (Oct 31 -> Nov 1 is Sat/Sun; use Nov 1 Sunday evening, after it)
        s, e = engine.overnight_window(dt.date(2026, 3, 8))          # Sunday of spring-forward
        self.assertEqual((s.hour, e.hour), (18, 8))
        self.assertEqual(e.astimezone(dt.timezone.utc) - s.astimezone(dt.timezone.utc), dt.timedelta(hours=14))

    def test_due_and_deadline(self):
        d = dt.date(2026, 12, 6)                                         # a Sunday
        self.assertEqual(engine.due_time("sunday", d).time(), dt.time(17, 15))
        self.assertEqual(engine.deadline("sunday", d).time(), dt.time(18, 0))
        self.assertEqual(engine.deadline("ny", dt.date(2026, 12, 1)).time(), dt.time(8, 0))


if __name__ == "__main__":
    unittest.main()
