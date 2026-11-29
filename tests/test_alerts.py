"""New alerts (levels changed, data release, wall touch, checkpoints) and the session replay path. No network."""
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402

import server  # noqa: E402
import store  # noqa: E402
from sessions import ET  # noqa: E402
from test_live_record import TempDB, at  # noqa: E402

TUE = dt.datetime(2026, 12, 1, 9, 0, tzinfo=ET)


def alerts(kind=None):
    return [a for a in store.alerts(100) if kind is None or a["kind"] == kind]


class LevelsChanged(TempDB):
    def setUp(self):
        super().setUp()
        self._file, server.LEVELS_FILE = server.LEVELS_FILE, Path(self.tmp.name) / "levels.json"

    def tearDown(self):
        server.LEVELS_FILE = self._file
        super().tearDown()

    def test_first_run_records_then_alerts_once_a_day_on_a_real_move(self):
        lv = {"gc_spot": 3650.0, "call_wall": 3700.0, "put_wall": 3640.0, "gamma_flip": 3570.0}
        server.levels_alert(TUE, lv)
        self.assertEqual(alerts("levels"), [])                                  # first time: just remember
        server.levels_alert(TUE, dict(lv, call_wall=3705.0))                   # 5 pts < 0.3% (~11): no alert
        self.assertEqual(alerts("levels"), [])
        server.levels_alert(TUE, dict(lv, call_wall=3720.0, put_wall=3625.0))
        a = alerts("levels")
        self.assertEqual(len(a), 1)
        self.assertIn("Call wall 3,700 → 3,720", a[0]["body"])
        self.assertIn("Put wall 3,640 → 3,625", a[0]["body"])
        server.levels_alert(TUE + dt.timedelta(hours=2), dict(lv, call_wall=3750.0))   # same day: no second alert
        self.assertEqual(len(alerts("levels")), 1)
        self.assertEqual(json.loads(server.LEVELS_FILE.read_text())["call_wall"], 3720.0)

    def test_quiet_outside_hours_and_weekends(self):
        lv = {"gc_spot": 3650.0, "call_wall": 3700.0}
        server.levels_alert(dt.datetime(2026, 12, 5, 9, 0, tzinfo=ET), lv)    # Saturday
        server.levels_alert(dt.datetime(2026, 12, 1, 20, 0, tzinfo=ET), lv)   # evening
        self.assertFalse(server.LEVELS_FILE.exists())


class Releases(TempDB):
    EV = [{"title": "CPI m/m", "time": "2026-12-01T08:30:00-05:00", "impact": "High", "forecast": "0.3%", "previous": "0.2%"},
          {"title": "Crude Oil Inventories", "time": "2026-12-01T08:40:00-05:00", "impact": "Medium"}]

    def test_heads_up_within_20_minutes_only_for_high_impact(self):
        self.record(at(2026, 12, 1, 7, 45), lean="bearish", score=-0.3)          # today's NY call (08:00-17:00)
        server.release_alerts(dt.datetime(2026, 12, 1, 8, 0, tzinfo=ET), self.EV)  # 30 min before: too early
        self.assertEqual(alerts("release"), [])
        server.release_alerts(dt.datetime(2026, 12, 1, 8, 15, tzinfo=ET), self.EV)
        server.release_alerts(dt.datetime(2026, 12, 1, 8, 20, tzinfo=ET), self.EV)  # same release: no repeat
        a = alerts("release")
        self.assertEqual(len(a), 1)
        self.assertEqual(a[0]["title"], "CPI m/m at 08:30 ET")
        self.assertIn("forecast 0.3%", a[0]["body"])
        self.assertIn("New York call: BEARISH", a[0]["body"])


class WallTouch(TempDB):
    def bars(self, high, low):
        idx = pd.date_range("2026-12-01 08:00", periods=3, freq="15min", tz=ET)
        return pd.DataFrame({"Open": [3650.0] * 3, "High": [3650, high, 3650], "Low": [3650, low, 3650],
                             "Close": [3650.0, 3652.0, 3655.0]}, index=idx)

    def setUp(self):
        super().setUp()
        _, row = self.record(at(2026, 12, 1, 7, 45))
        with store._conn() as c:
            p = json.loads(c.execute("SELECT payload FROM calls WHERE id=?", (row["id"],)).fetchone()[0])
            p["levels"] = {"call_wall": 3700.0, "put_wall": 3600.0}
            c.execute("UPDATE calls SET payload=? WHERE id=?", (json.dumps(p), row["id"]))

    def test_touch_alert_once_and_labelled_untested(self):
        now = dt.datetime(2026, 12, 1, 9, 0, tzinfo=ET)
        server.touch_alerts(now, self.bars(3690, 3640))                        # nowhere near
        self.assertEqual(alerts("touch"), [])
        server.touch_alerts(now, self.bars(3699, 3640))                        # within 0.05% of 3700
        server.touch_alerts(now, self.bars(3702, 3640))                        # already alerted
        a = alerts("touch")
        self.assertEqual([x["title"] for x in a], ["Gold reached the call wall 3,700"])
        self.assertIn("untested", a[0]["body"])

    def test_not_outside_the_session(self):
        server.touch_alerts(dt.datetime(2026, 12, 1, 18, 0, tzinfo=ET), self.bars(3705, 3590))
        self.assertEqual(alerts("touch"), [])


class Checkpoints(TempDB):
    def test_live_record_checkpoint_fires_once_at_15(self):
        for i in range(15):
            d = dt.date(2020, 1, 6) + dt.timedelta(days=i)
            _, row = self.record(dt.datetime.combine(d, dt.time(7, 45), ET), day=d)
            with store._conn() as c:
                c.execute("UPDATE calls SET result=? WHERE id=?", ("win" if i % 3 else "loss", row["id"]))
        server.checkpoint_alerts()
        server.checkpoint_alerts()
        a = alerts("checkpoint")
        self.assertEqual([x["title"] for x in a], ["Checkpoint: Live record now judged (New York)"])
        self.assertIn("15 graded calls", a[0]["body"])

    def test_sunday_evening_count(self):
        d = dt.date(2020, 1, 5)                                                  # a Sunday
        _, row = self.record(dt.datetime.combine(d, dt.time(17, 31), ET), kind="overnight", day=d)
        with store._conn() as c:
            c.execute("UPDATE calls SET result='win' WHERE id=?", (row["id"],))
        self.assertEqual(store.sunday_evening_count(), 1)


class MonthlyReport(TempDB):
    def test_sent_on_the_first_once_with_last_months_numbers(self):
        for i, res in enumerate(("win", "win", "loss")):
            d = dt.date(2026, 11, 2) + dt.timedelta(days=i)
            _, row = self.record(dt.datetime.combine(d, dt.time(7, 45), ET), day=d)
            with store._conn() as c:
                c.execute("UPDATE calls SET result=? WHERE id=?", (res, row["id"]))
        server.monthly_report(dt.datetime(2026, 12, 1, 9, 0, tzinfo=ET))         # before 09:30: not yet
        self.assertEqual(alerts("report"), [])
        server.monthly_report(dt.datetime(2026, 12, 1, 10, 0, tzinfo=ET))
        server.monthly_report(dt.datetime(2026, 12, 1, 11, 0, tzinfo=ET))
        server.monthly_report(dt.datetime(2026, 12, 2, 10, 0, tzinfo=ET))         # not the 1st
        a = alerts("report")
        self.assertEqual([x["title"] for x in a], ["Monthly report: November 2026"])
        body = a[0]["body"]
        self.assertIn("November: 2/3 (67%) directional calls right", body)
        self.assertIn("NY 67% of 3 vs backtest", body)
        self.assertIn("Next checkpoint: NY live record judged in 12 more graded calls.", body)
        self.assertIn("in-sample", body)


class PublicLogsStayQuiet(unittest.TestCase):
    """GitHub Actions logs of a public repo are public: the server log must not print there."""

    def test_no_printing_in_github_actions(self):
        import contextlib
        import io
        import os
        saved = os.environ.get("GITHUB_ACTIONS")
        try:
            os.environ["GITHUB_ACTIONS"] = "true"
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                server.log("asia call for 2026-12-01 (official): bullish (+0.21)")
            self.assertEqual(out.getvalue(), "")
            self.assertIn("bullish (+0.21)", server.log_lines[-1])          # still kept for the encrypted state
        finally:
            if saved is None:
                os.environ.pop("GITHUB_ACTIONS", None)
            else:
                os.environ["GITHUB_ACTIONS"] = saved

    def test_cloud_run_prints_nothing_about_calls(self):
        src = (Path(__file__).resolve().parents[1] / "cloud_run.py").read_text(encoding="utf-8")
        prints = [ln for ln in src.splitlines() if "print(" in ln]
        for ln in prints:
            self.assertNotIn("lean", ln)
            self.assertNotIn("calls}", ln)


class SessionReplayPath(TempDB):
    def test_graded_call_keeps_its_path(self):
        d = dt.date(2020, 1, 2)
        self.record(at(2020, 1, 2, 7, 45), day=d)
        idx = pd.date_range("2020-01-02 08:00", periods=4, freq="15min", tz=ET)
        store.session_bars = lambda *a: pd.DataFrame({"Open": [1.0] * 4, "High": [2010, 2012, 2015, 2011],
                                                       "Low": [1995, 2001, 2004, 2003], "Close": [2005, 2010, 2008, 2009]},
                                                      index=idx)
        store.price_at = lambda t, w, side="after": (2000.0, w) if side == "after" else (2009.0, w)
        store.grade_pending()
        p = store.get("ny", d)["payload"]["path"]
        self.assertEqual((p["c"], p["hi"], p["lo"], p["ref"], p["step_min"]), ([2005, 2010, 2008, 2009], 2015, 1995, 2000.0, 15))
        b = store.briefs()[0]["payload"]
        self.assertIn("path", b)


if __name__ == "__main__":
    unittest.main()
