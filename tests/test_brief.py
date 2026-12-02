"""The brief notification (brief.py): built only from the call, honest conviction wording, short first line."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import brief  # noqa: E402

STATS = {"models": {"ny": {"honest": {"always_bullish_same": 0.528}}, "asia": {"honest": {"always_bullish_same": 0.517}}}}


def call(kind="ny", lean="bearish", grade="weak", tested=None, **payload):
    tested = tested if tested is not None else {"hit": 0.555, "n": 146, "model": kind, "subset": None}
    votes = payload.pop("votes", [
        {"key": "overnight", "name": "Overnight move (Asia + London)", "value": -0.8, "weight": 1.0},
        {"key": "trend", "name": "Trend (20/50-day averages)", "value": -0.5, "weight": 1.0},
        {"key": "news", "name": "News and headlines", "value": 0.4, "weight": 0.5}])
    start, end = (("2026-12-01T08:00:00-05:00", "2026-12-01T17:00:00-05:00") if kind != "asia"
                  else ("2026-11-29T18:00:00-05:00", "2026-11-30T02:00:00-05:00"))
    return {"kind": kind, "start": start, "end": end,
            "payload": {"combined": {"lean": lean, "score": -0.3, "grade": grade, "tested": tested}, "votes": votes,
                        "range": {"half": 40.6, "lo": 3634.0, "hi": 3715.2},
                        "events": [{"title": "CPI m/m", "time": "2026-12-01T08:30:00-05:00", "impact": "High"},
                                   {"title": "Crude Oil Inventories", "time": "2026-12-01T10:30:00-05:00", "impact": "Medium"}],
                        "inputs": {"status": "ok"}, "meta": {"official": True, "delayed": False}, **payload}}


class BriefNotification(unittest.TestCase):
    def test_full_brief(self):
        title, body = brief.notification(call(), STATS)
        self.assertEqual(title, "New York: BEARISH ↘ · low conviction")
        lines = body.split("\n")
        self.assertEqual(lines[0], "backtest 56% in-sample vs 53% always bullish · 08:00–17:00 ET")
        self.assertIn("Range ±41 (3,634–3,715)", lines)
        self.assertIn("For: Overnight move, Trend", lines)
        self.assertIn("Against: News and headlines", lines)
        self.assertIn("Data: CPI m/m 08:30 ET", lines)                 # high-impact only
        self.assertNotIn("Crude", body)

    def test_sunday_evening_says_no_edge(self):
        t = {"hit": 0.471, "n": 70, "model": "asia", "subset": "sunday_evening", "always_bullish": 0.5}
        title, body = brief.notification(call("asia", "bullish", tested=t), STATS)
        self.assertEqual(title, "Asia: BULLISH ↗ · no tested edge")
        self.assertTrue(body.startswith("Sunday evenings: backtest 47% in-sample vs 50% always bullish"))

    def test_strong_neutral_and_unrated(self):
        self.assertTrue(brief.notification(call(grade="strong"), STATS)[0].endswith("higher conviction"))
        t, b = brief.notification(call(lean="neutral"), STATS)
        self.assertEqual(t, "New York: NEUTRAL → · no clear lean")
        self.assertNotIn("Against", b)
        self.assertTrue(brief.notification(call(tested={}), STATS)[0].endswith("not rated"))

    def test_warnings(self):
        _, b = brief.notification(call(inputs={"status": "degraded", "text": "missing VIX"},
                                       meta={"official": False, "due": "2026-12-01T07:35:00-05:00"}), STATS)
        self.assertIn("⚠ Incomplete data: missing VIX", b)
        self.assertIn("Preview: remade at 07:35 ET", b)
        _, b = brief.notification(call(meta={"official": True, "delayed": True}), STATS)
        self.assertIn("Delayed", b)
        _, b = brief.notification(call(votes=[{"key": "trend", "name": "Trend", "value": -1.0, "weight": 1.0}]), STATS)
        self.assertIn("Against: nothing in the model", b)


class PastBriefs(__import__("test_live_record").TempDB):
    def test_only_official_calls_with_a_trimmed_payload(self):
        import datetime as dt
        import store
        from test_live_record import at
        self.record(at(2026, 12, 1, 7, 45), day=dt.date(2026, 12, 1))                      # official
        self.record(at(2026, 12, 2, 6, 0), day=dt.date(2026, 12, 2), trigger="manual")     # preview
        self.record(at(2026, 12, 1, 9, 0), day=dt.date(2026, 12, 1), lean="bullish")       # re-run: archived
        with store._conn() as c:
            row = c.execute("SELECT id, payload FROM calls WHERE day='2026-12-01'").fetchone()
            p = __import__("json").loads(row["payload"])
            p.update(levels={"call_wall": 1}, research={"x": 1}, writeup={"headline": "h", "summary": "s", "watch": [],
                                                                        "source": "ai"}, writeup_extra="long")
            c.execute("UPDATE calls SET payload=?, result='win', move=0.004 WHERE id=?", (__import__("json").dumps(p), row["id"]))
        b = store.briefs()
        self.assertEqual([(x["day"], x["lean"], x["result"]) for x in b], [("2026-12-01", "bullish", "win")])
        self.assertNotIn("levels", b[0]["payload"])
        self.assertNotIn("research", b[0]["payload"])
        self.assertEqual(b[0]["payload"]["writeup"], {"headline": "h", "summary": "s", "watch": [], "source": "ai"})
        self.assertIn("meta", b[0]["payload"])


if __name__ == "__main__":
    unittest.main()
