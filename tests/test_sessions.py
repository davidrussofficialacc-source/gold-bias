"""Session definitions (sessions.py), DST, and the chronology / no-look-ahead rules in the backtest and ranges.

Uses synthetic hourly bars, so no network.
"""
import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import backtest as B  # noqa: E402
import engine  # noqa: E402
import ranges  # noqa: E402
import sessions  # noqa: E402
from sessions import ET  # noqa: E402

UTC = dt.timezone.utc


def bars(start: str, end: str) -> pd.DataFrame:
    """Hourly OHLC bars (ET) every hour between start and end, price = 1000 + hours elapsed."""
    idx = pd.date_range(pd.Timestamp(start, tz=ET), pd.Timestamp(end, tz=ET), freq="1h", inclusive="left")
    p = 1000.0 + np.arange(len(idx))
    return pd.DataFrame({"Open": p, "High": p + 0.5, "Low": p - 0.5, "Close": p + 0.25}, index=idx)


class Definitions(unittest.TestCase):
    def test_windows(self):
        d = dt.date(2026, 12, 1)                                     # a Tuesday
        self.assertEqual(sessions.window("ny", d), (dt.datetime(2026, 12, 1, 8, tzinfo=ET), dt.datetime(2026, 12, 1, 17, tzinfo=ET)))
        self.assertEqual(sessions.window("overnight", d)[1], dt.datetime(2026, 12, 2, 8, tzinfo=ET))
        self.assertEqual(sessions.window("asia", d)[1], dt.datetime(2026, 12, 2, 2, tzinfo=ET))
        s, e = sessions.window("sunday", dt.date(2026, 12, 6))
        self.assertEqual((s, e), (dt.datetime(2026, 12, 4, 17, tzinfo=ET), dt.datetime(2026, 12, 6, 19, tzinfo=ET)))
        self.assertEqual({k: sessions.hours(k) for k in ("ny", "overnight", "asia")}, {"ny": 9, "overnight": 14, "asia": 8})

    def test_which_days_have_a_session(self):
        week = [dt.date(2026, 11, 30) + dt.timedelta(days=i) for i in range(7)]   # Mon .. Sun
        has = lambda k: [sessions.has_session(k, d) for d in week]
        self.assertEqual(has("ny"), [True] * 5 + [False] * 2)
        self.assertEqual(has("overnight"), [True] * 4 + [False, False, True])        # Sun-Thu evenings
        self.assertEqual(has("asia"), has("overnight"))
        self.assertEqual(has("sunday"), [False] * 6 + [True])

    def test_engine_uses_the_same_definitions(self):
        d = dt.date(2026, 12, 1)
        for k, f in (("ny", engine.ny_window), ("overnight", engine.overnight_window), ("asia", engine.asia_window)):
            self.assertEqual(f(d), sessions.window(k, d))
            self.assertEqual(ranges.HOURS[k], sessions.hours(k))
        self.assertEqual(engine.sunday_window(dt.date(2026, 12, 6)), sessions.window("sunday", dt.date(2026, 12, 6)))
        self.assertEqual(engine.DUE["ny"], dt.time(7, 35))
        # every official call is due before its session starts (Sunday: before the 18:00 reopen)
        for k in ("ny", "overnight", "asia", "sunday"):
            day = next(dt.date(2026, 11, 30) + dt.timedelta(days=i) for i in range(7)
                       if sessions.has_session(k, dt.date(2026, 11, 30) + dt.timedelta(days=i)))
            self.assertLess(sessions.due_time(k, day), sessions.deadline(k, day))

    def test_no_session_spans_a_dst_switch(self):
        # 2024-2027: the clock length in UTC must equal the nominal hours, so DST never stretches a session
        day = dt.date(2024, 1, 1)
        while day < dt.date(2028, 1, 1):
            for k in ("ny", "overnight", "asia"):
                if sessions.has_session(k, day):
                    s, e = sessions.window(k, day)
                    self.assertEqual((e.astimezone(UTC) - s.astimezone(UTC)).total_seconds() / 3600,
                                     sessions.hours(k), f"{k} {day}")
            if sessions.has_session("sunday", day):
                s, e = sessions.window("sunday", day)
                self.assertIn((e.astimezone(UTC) - s.astimezone(UTC)).total_seconds() / 3600, (49, 50, 51))
            day += dt.timedelta(days=1)

    def test_dst_moves_utc_not_the_clock(self):
        summer, winter = sessions.window("ny", dt.date(2026, 7, 1))[0], sessions.window("ny", dt.date(2026, 12, 1))[0]
        self.assertEqual((summer.hour, winter.hour), (8, 8))
        self.assertEqual((summer.astimezone(UTC).hour, winter.astimezone(UTC).hour), (12, 13))
        # first Sunday-evening session after each switch (2026: Mar 8 spring forward, Nov 1 fall back)
        for sunday, utc_hour in ((dt.date(2026, 3, 8), 22), (dt.date(2026, 11, 1), 23)):
            self.assertEqual(sessions.window("asia", sunday)[0].astimezone(UTC).hour, utc_hour)

    def test_last_close_known_at_call_time(self):
        tue = dt.date(2026, 12, 1)
        self.assertEqual(sessions.last_close_day("ny", tue), dt.date(2026, 11, 30))      # 07:35: yesterday
        self.assertEqual(sessions.last_close_day("asia", tue), tue)                       # 17:30: today
        self.assertEqual(sessions.last_close_day("overnight", tue), tue)


class HourlySlices(unittest.TestCase):
    h = bars("2026-11-29 17:00", "2026-12-02 12:00")                 # Sun 17:00 -> Wed 12:00

    def test_ny_takes_08_to_16_bars_only(self):
        seg = sessions.hourly_slice(self.h, "ny", dt.date(2026, 11, 30))
        self.assertEqual([t.hour for t in seg.index], list(range(8, 17)))       # the 17:00 bar is outside

    def test_asia_and_overnight_include_sunday_evening(self):
        a = sessions.hourly_slice(self.h, "asia", dt.date(2026, 11, 29))
        o = sessions.hourly_slice(self.h, "overnight", dt.date(2026, 11, 29))
        self.assertEqual(a.index[0], pd.Timestamp("2026-11-29 18:00", tz=ET))
        self.assertEqual(len(a), 8)
        self.assertEqual(o.index[-1], pd.Timestamp("2026-11-30 07:00", tz=ET))
        self.assertEqual(len(o), 14)

    def test_incomplete_or_missing_sessions_are_skipped(self):
        late = self.h[self.h.index != pd.Timestamp("2026-11-30 08:00", tz=ET)]  # first bar missing
        self.assertIsNone(sessions.hourly_slice(late, "ny", dt.date(2026, 11, 30)))
        thin = self.h[(self.h.index < pd.Timestamp("2026-11-30 11:00", tz=ET))]  # only 3 NY bars
        self.assertIsNone(sessions.hourly_slice(thin, "ny", dt.date(2026, 11, 30)))
        self.assertIsNone(sessions.hourly_slice(self.h, "asia", dt.date(2026, 12, 4)))  # Friday evening


class NoLookAhead(unittest.TestCase):
    def test_overnight_move_stops_before_the_ny_open(self):
        h = bars("2026-11-30 17:00", "2026-12-01 17:00")
        start = pd.Timestamp("2026-12-01 08:00", tz=ET)
        m = B.overnight_move(h, pd.Timestamp("2026-11-30"), start)
        # from the 18:00 open (1001) to the 07:00 bar's close (1014.25); nothing at or after 08:00
        self.assertAlmostEqual(m, 1014.25 / 1001 - 1)
        h2 = h.copy()
        h2.loc[h2.index >= start, ["Open", "Close"]] = 99999.0          # change the future: no effect
        self.assertEqual(B.overnight_move(h2, pd.Timestamp("2026-11-30"), start), m)

    def test_backtest_uses_the_close_known_at_call_time(self):
        days = [pd.Timestamp(d) for d in ("2026-11-26", "2026-11-27", "2026-11-30", "2026-12-01")]   # Thu Fri Mon Tue
        self.assertEqual(B.known_close(days, "ny", "2026-12-01"), pd.Timestamp("2026-11-30"))   # Tue NY: Mon close
        self.assertEqual(B.known_close(days, "ny", "2026-11-30"), pd.Timestamp("2026-11-27"))   # Mon NY: Fri close
        self.assertEqual(B.known_close(days, "asia", "2026-11-29"), pd.Timestamp("2026-11-27"))  # Sun evening: Fri
        self.assertEqual(B.known_close(days, "asia", "2026-12-01"), pd.Timestamp("2026-12-01"))  # Tue evening: Tue
        self.assertIsNone(B.known_close(days, "ny", "2026-11-26"))

    def test_range_uses_gvz_known_before_the_call(self):
        h = bars("2026-11-29 17:00", "2026-12-02 12:00")
        gvz = pd.Series({pd.Timestamp("2026-11-27"): 20.0, pd.Timestamp("2026-11-30"): 30.0,
                         pd.Timestamp("2026-12-01"): 40.0})
        mv = ranges.session_moves(h, gvz, "ny")
        self.assertEqual(mv.loc[pd.Timestamp("2026-11-30"), "gvz"], 20.0)    # Mon NY: Friday's GVZ
        self.assertEqual(mv.loc[pd.Timestamp("2026-12-01"), "gvz"], 30.0)    # Tue NY: Monday's, not Tuesday's
        a = ranges.session_moves(h, gvz, "asia")
        self.assertEqual(a.loc[pd.Timestamp("2026-11-30"), "gvz"], 30.0)     # Mon evening: Monday's close

    def test_walk_forward_never_uses_later_sessions(self):
        z = pd.Series(np.random.default_rng(3).gamma(2.0, 0.5, 200))
        hits = ranges.walk_forward_hits(z)
        z2 = z.copy()
        z2.iloc[150:] = 1000.0                                      # wreck the future
        self.assertEqual(ranges.walk_forward_hits(z2)[:150 - ranges.WINDOW], hits[:150 - ranges.WINDOW])
        self.assertEqual(len(hits), 200 - ranges.WINDOW)

    def test_fit_k_uses_only_the_last_window(self):
        z = pd.Series([100.0] * 50 + list(np.linspace(0.1, 1.0, ranges.WINDOW)))
        self.assertAlmostEqual(ranges.fit_k(z), float(np.quantile(np.linspace(0.1, 1.0, ranges.WINDOW), ranges.TARGET)))


if __name__ == "__main__":
    unittest.main()
