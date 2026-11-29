"""Notes backup/restore, your price alerts, and the export rows. No network."""
import datetime as dt
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402

import server  # noqa: E402
import store  # noqa: E402
import usernotes  # noqa: E402
import vault  # noqa: E402
from sessions import ET  # noqa: E402
from test_live_record import TempDB, at  # noqa: E402

PW = "pw for tests"


class BackupAndRestore(unittest.TestCase):
    def test_url(self):
        self.assertEqual(usernotes.notes_url("https://x.workers.dev/state"), "https://x.workers.dev/notes")
        self.assertEqual(usernotes.notes_url(""), "")

    def test_worker_copy_is_backed_up(self):
        blob, what = usernotes.sync("u", None, PW, fetch_fn=lambda u: (200, "NEW"), upload_fn=None)
        self.assertEqual((blob, what), ("NEW", "backed up"))

    def test_lost_worker_copy_is_restored_from_backup(self):
        sent = []
        blob, what = usernotes.sync("u", "OLD", PW, fetch_fn=lambda u: (404, None),
                                    upload_fn=lambda u, t, p: sent.append(t) or 200)
        self.assertEqual((blob, sent), ("OLD", ["OLD"]))
        self.assertIn("restored", what)

    def test_unreachable_worker_keeps_the_last_backup(self):
        blob, what = usernotes.sync("u", "OLD", PW, fetch_fn=lambda u: (0, None), upload_fn=None)
        self.assertEqual(blob, "OLD")
        self.assertIn("kept", what)
        self.assertEqual(usernotes.sync("u", None, PW, fetch_fn=lambda u: (404, None), upload_fn=None),
                         (None, "no notes yet"))

    def test_decrypt_and_alert_parsing(self):
        blob = vault.encrypt(json.dumps({"ny:2026-12-01": {"text": "x"},
                                         "__alerts__": [{"id": "a1", "price": "3700", "dir": "above", "created": "2026-12-01T13:00:00Z"},
                                                        {"id": "bad"}]}).encode(), PW)
        notes = usernotes.decrypt(blob, PW)
        self.assertEqual([a["id"] for a in usernotes.price_alerts(notes)], ["a1"])     # malformed entry skipped
        self.assertEqual(usernotes.decrypt(blob, "wrong"), {})
        self.assertEqual(usernotes.decrypt(None, PW), {})


class PriceAlerts(TempDB):
    def setUp(self):
        super().setUp()
        self.saved = server.USER_NOTES

    def tearDown(self):
        server.USER_NOTES = self.saved
        super().tearDown()

    def bars(self, highs, lows):
        idx = pd.date_range("2026-12-01 08:00", periods=len(highs), freq="15min", tz=ET)
        return pd.DataFrame({"Open": 3650.0, "High": highs, "Low": lows, "Close": 3655.0}, index=idx)

    def test_fires_once_on_a_spike_between_runs(self):
        server.USER_NOTES = {"__alerts__": [
            {"id": "up", "price": 3700, "dir": "above", "created": "2026-12-01T13:10:00Z", "note": "take profit"},   # 08:10 ET
            {"id": "dn", "price": 3600, "dir": "below", "created": "2026-12-01T13:10:00Z"}]}
        now = dt.datetime(2026, 12, 1, 9, 0, tzinfo=ET)
        server.price_alerts(now, self.bars([3660, 3702, 3670, 3665], [3640, 3650, 3645, 3640]))   # spike at 08:15
        server.price_alerts(now, self.bars([3660, 3702, 3670, 3665], [3640, 3650, 3645, 3640]))
        a = [x for x in store.alerts(50) if x["kind"] == "price"]
        self.assertEqual([x["title"] for x in a], ["Gold reached 3,700.0 (your alert)"])
        self.assertIn("take profit", a[0]["body"])
        self.assertEqual(list(server.price_alert_status()), ["up"])

    def test_ignores_prices_before_the_alert_was_set(self):
        server.USER_NOTES = {"__alerts__": [{"id": "up", "price": 3700, "dir": "above", "created": "2026-12-01T13:31:00Z"}]}   # 08:31
        server.price_alerts(dt.datetime(2026, 12, 1, 9, 0, tzinfo=ET), self.bars([3710, 3690, 3680], [3640, 3640, 3640]))
        self.assertEqual([x for x in store.alerts(50) if x["kind"] == "price"], [])


class Export(TempDB):
    def test_official_calls_only_flattened(self):
        d = dt.date(2020, 1, 2)
        self.record(at(2020, 1, 2, 7, 45), day=d)                                  # official
        self.record(at(2020, 1, 3, 6, 0), day=dt.date(2020, 1, 3), trigger="manual")   # preview: not exported
        rows = store.export_rows()
        self.assertEqual([(r["kind"], r["day"], r["lean"]) for r in rows], [("ny", "2020-01-02", "bullish")])
        for col in ("result", "move_pct", "range_half", "model", "grading", "backtest_hit"):
            self.assertIn(col, rows[0])


if __name__ == "__main__":
    unittest.main()
