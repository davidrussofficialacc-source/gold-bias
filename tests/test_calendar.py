"""Exchange holidays (trading_calendar.py) and what they do to sessions, the schedule and the phone watchdog."""
import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import engine  # noqa: E402
import server  # noqa: E402
import sessions  # noqa: E402
import trading_calendar as tc  # noqa: E402
from sessions import ET  # noqa: E402

D = dt.date


class Rules(unittest.TestCase):
    def test_easter(self):
        self.assertEqual([tc.easter(y) for y in (2024, 2025, 2026, 2027)],
                         [D(2024, 3, 31), D(2025, 4, 20), D(2026, 4, 5), D(2027, 3, 28)])

    def test_known_dates(self):
        self.assertEqual(tc.status(D(2026, 12, 25)), ("closed", "Christmas"))
        self.assertEqual(tc.status(D(2026, 12, 24)), ("short", "Christmas Eve"))
        self.assertEqual(tc.status(D(2027, 1, 1)), ("closed", "New Year's Day"))
        self.assertEqual(tc.status(D(2026, 4, 3)), ("closed", "Good Friday"))
        self.assertEqual(tc.status(D(2026, 11, 26)), ("short", "Thanksgiving"))
        self.assertEqual(tc.status(D(2026, 11, 27)), ("short", "day after Thanksgiving"))
        self.assertEqual(tc.status(D(2026, 1, 19)), ("short", "Martin Luther King Jr. Day"))
        self.assertEqual(tc.status(D(2026, 7, 3)), ("short", "Independence Day"))     # Jul 4 is a Saturday
        self.assertEqual(tc.status(D(2026, 12, 1)), ("open", None))

    def test_weekend_christmas_is_observed(self):
        self.assertEqual(tc.status(D(2027, 12, 24))[0], "closed")      # Christmas 2027 is a Saturday
        self.assertEqual(tc.status(D(2027, 12, 23)), ("short", "Christmas Eve"))
        self.assertEqual(tc.status(D(2022, 12, 26))[0], "closed")      # Christmas 2022 was a Sunday


class Sessions(unittest.TestCase):
    def test_christmas_2026(self):
        # Thu Dec 24: NY runs (short); no evening session (it belongs to the closed Fri Dec 25)
        self.assertTrue(sessions.has_session("ny", D(2026, 12, 24)))
        self.assertIn("Christmas Eve", sessions.holiday_note("ny", D(2026, 12, 24)))
        self.assertFalse(sessions.has_session("overnight", D(2026, 12, 24)))
        self.assertFalse(sessions.has_session("asia", D(2026, 12, 24)))
        self.assertFalse(sessions.has_session("ny", D(2026, 12, 25)))
        # Sunday Dec 27 reopens for Monday Dec 28
        self.assertTrue(sessions.has_session("sunday", D(2026, 12, 27)))
        self.assertTrue(sessions.has_session("asia", D(2026, 12, 27)))

    def test_new_year_and_good_friday(self):
        self.assertFalse(sessions.has_session("overnight", D(2026, 12, 31)))     # evening before Jan 1
        self.assertFalse(sessions.has_session("ny", D(2027, 1, 1)))
        self.assertFalse(sessions.has_session("asia", D(2026, 4, 2)))            # evening before Good Friday
        self.assertTrue(sessions.has_session("ny", D(2026, 4, 2)))

    def test_holiday_monday_still_trades_short(self):
        self.assertTrue(sessions.has_session("sunday", D(2026, 1, 18)))          # MLK Monday is open (short)
        self.assertTrue(sessions.has_session("ny", D(2026, 1, 19)))
        self.assertIn("Martin Luther King", sessions.holiday_note("asia", D(2026, 1, 18)))  # Sun evening -> Mon

    def test_live_session_reads_holiday(self):
        s = engine.current_session(dt.datetime(2026, 12, 25, 10, 0, tzinfo=ET))
        self.assertEqual(s, {"name": "Holiday (Christmas)", "open": False})
        s = engine.current_session(dt.datetime(2026, 12, 24, 19, 0, tzinfo=ET))  # Thu evening, no reopen
        self.assertFalse(s["open"])
        self.assertTrue(engine.current_session(dt.datetime(2026, 12, 24, 10, 0, tzinfo=ET))["open"])


class ScheduleAndPhone(unittest.TestCase):
    def test_upcoming_skips_christmas(self):
        # Thu Dec 24 noon: no evening calls that day, nothing on Christmas or Saturday -> Sunday Dec 27
        nxt = server.upcoming_calls(dt.datetime(2026, 12, 24, 12, 0, tzinfo=ET), 3)
        self.assertEqual([(c["kind"], c["day"], c["due"][11:16]) for c in nxt],
                         [("sunday", "2026-12-27", "17:15"), ("overnight", "2026-12-27", "17:30"),
                          ("asia", "2026-12-27", "17:30")])

    def test_quiet_slots_for_the_phone(self):
        q = server.quiet_slots(dt.datetime(2026, 12, 20, 12, 0, tzinfo=ET), days=15)
        self.assertIn("2026-12-24|evening", q)
        self.assertIn("2026-12-25|ny", q)
        self.assertIn("2026-12-31|evening", q)
        self.assertNotIn("2026-12-24|ny", q)                                    # Christmas Eve NY happens
        self.assertNotIn("2026-12-27|sunday", q)

    def test_upcoming_list_for_the_app(self):
        u = tc.upcoming(D(2026, 12, 20), 15)
        self.assertEqual([(x["date"], x["status"]) for x in u],
                         [("2026-12-24", "short"), ("2026-12-25", "closed"), ("2027-01-01", "closed")])


if __name__ == "__main__":
    unittest.main()
