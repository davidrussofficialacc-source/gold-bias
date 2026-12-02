"""Your time zone in notification texts (usertime.py, brief.notification). Offline."""
import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import brief  # noqa: E402
import usertime  # noqa: E402
from sessions import ET  # noqa: E402

T = dt.datetime(2026, 12, 2, 8, 0, tzinfo=ET)


class UserTime(unittest.TestCase):
    def tearDown(self):
        usertime.configure(None)

    def test_new_york_only_until_a_zone_is_known(self):
        usertime.configure(None)
        self.assertEqual(usertime.at(T), "08:00 ET")
        self.assertEqual(usertime.span(T, T + dt.timedelta(hours=9)), "08:00–17:00 ET")

    def test_both_by_default_once_known(self):
        usertime.configure({"__settings__": {"tz": "Asia/Manila", "tz_mode": "et"}})   # app shows ET; phone still both
        self.assertEqual(usertime.at(T), "08:00 ET (21:00 GMT+8)")
        self.assertEqual(usertime.span(T, T + dt.timedelta(hours=9)), "08:00–17:00 ET (21:00–06:00 GMT+8)")
        self.assertEqual(usertime.at(T, "%a %H:%M"), "Wed 08:00 ET (Wed 21:00 GMT+8)")

    def test_my_time_only(self):
        usertime.configure({"__settings__": {"tz": "Asia/Kolkata", "tz_mode": "local"}})
        self.assertEqual(usertime.at(T), "18:30 GMT+5:30")

    def test_new_york_user_and_bad_zone(self):
        usertime.configure({"__settings__": {"tz": "America/New_York", "tz_mode": "both"}})
        self.assertEqual(usertime.at(T), "08:00 ET")                    # same zone: no duplicate
        usertime.configure({"__settings__": {"tz": "Not/AZone"}})
        self.assertEqual(usertime.at(T), "08:00 ET")

    def test_overnight_notification_has_london_without_a_lean(self):
        usertime.configure({"__settings__": {"tz": "Asia/Manila", "tz_mode": "both"}})
        s = dt.datetime(2026, 12, 2, 18, 0, tzinfo=ET)
        c = {"kind": "overnight", "start": s.isoformat(), "end": (s + dt.timedelta(hours=14)).isoformat(),
             "payload": {"combined": {"lean": "bullish"}, "votes": []}}
        _, body = brief.notification(c, {})
        line = next(x for x in body.splitlines() if x.startswith("London"))
        self.assertEqual(line, "London 02:00–08:00 ET (15:00–21:00 GMT+8): no call (gold rose in ~56% of London sessions)")
        self.assertNotIn("London", brief.notification(dict(c, kind="asia"), {})[1])   # once, on the overnight one

    def test_call_notification(self):
        usertime.configure({"__settings__": {"tz": "Asia/Manila", "tz_mode": "both"}})
        c = {"kind": "ny", "start": T.isoformat(), "end": (T + dt.timedelta(hours=9)).isoformat(),
             "payload": {"combined": {"lean": "neutral"}, "votes": [],
                         "events": [{"title": "CPI", "impact": "High", "time": (T + dt.timedelta(minutes=30)).isoformat()}],
                         "meta": {"official": False, "due": (T - dt.timedelta(minutes=25)).isoformat()}}}
        _, body = brief.notification(c, {})
        self.assertIn("08:00–17:00 ET (21:00–06:00 GMT+8)", body)
        self.assertIn("CPI 08:30 ET (21:30 GMT+8)", body)
        self.assertIn("remade at 07:35 ET (20:35 GMT+8)", body)


if __name__ == "__main__":
    unittest.main()
