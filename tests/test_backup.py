"""Backup gold price cross-check (backup.py) and the System-status error ageing (server.pipeline_ok). Offline."""
import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402

import backup  # noqa: E402
import server  # noqa: E402
import store  # noqa: E402
from sessions import ET  # noqa: E402


def frame(start: dt.datetime, closes: list[float]) -> pd.DataFrame:
    idx = pd.DatetimeIndex([start + dt.timedelta(minutes=15 * i) for i in range(len(closes))])
    opens = [closes[0]] + closes[:-1]
    return pd.DataFrame({"Open": opens, "High": closes, "Low": closes, "Close": closes}, index=idx)


class CrossCheck(unittest.TestCase):
    NOW = dt.datetime(2026, 12, 2, 10, 0, tzinfo=ET)          # Wednesday, gold trading

    def setUp(self):
        self._bars = backup.bars

    def tearDown(self):
        backup.bars = self._bars

    def tok(self, closes, end=None):
        end = end or self.NOW - dt.timedelta(minutes=15)
        return frame(end - dt.timedelta(minutes=15 * (len(closes) - 1)), closes)

    def test_agree(self):
        y = self.tok([3600 + i for i in range(12)])                       # +0.31% over the window
        backup.bars = lambda: ("Coinbase", self.tok([3570 + i * 0.99 for i in range(12)]), [])
        r = backup.crosscheck(y, self.NOW)
        self.assertEqual(r["status"], "ok", r)
        self.assertEqual(r["source"], "Coinbase PAXG")

    def test_disagree(self):
        y = self.tok([3600 + 3 * i for i in range(12)])                   # about +0.9%
        backup.bars = lambda: ("Kraken", self.tok([3570.0] * 12), [])     # flat
        r = backup.crosscheck(y, self.NOW)
        self.assertEqual(r["status"], "disagree")
        self.assertIn("may have a bad price", r["note"])

    def test_yahoo_late_only_while_gold_trades(self):
        y = self.tok([3600.0] * 12, end=self.NOW - dt.timedelta(hours=2))  # Yahoo's last bar 2 h old
        backup.bars = lambda: ("Coinbase", self.tok([3570.0] * 12), [])
        self.assertEqual(backup.crosscheck(y, self.NOW)["status"], "yahoo late")
        sat = dt.datetime(2026, 12, 5, 12, tzinfo=ET)                      # Saturday: gold shut, the token trades
        backup.bars = lambda: ("Coinbase", self.tok([3570.0] * 12, end=sat - dt.timedelta(minutes=15)), [])
        self.assertNotEqual(backup.crosscheck(y, sat)["status"], "yahoo late")

    def test_unavailable(self):
        backup.bars = lambda: (None, None, ["Coinbase: SSLError", "Kraken: HTTPError"])
        r = backup.crosscheck(None, self.NOW)
        self.assertEqual(r["status"], "unavailable")
        self.assertIn("Kraken", r["note"])

    def test_gold_trading_hours(self):
        t = lambda d, h: dt.datetime(2026, 12, d, h, tzinfo=ET)
        self.assertTrue(backup.gold_trading(t(2, 10)))         # Wed morning
        self.assertFalse(backup.gold_trading(t(2, 17)))        # daily break
        self.assertFalse(backup.gold_trading(t(4, 18)))        # Friday evening
        self.assertFalse(backup.gold_trading(t(6, 12)))        # Sunday midday
        self.assertTrue(backup.gold_trading(t(6, 19)))         # Sunday evening reopen
        self.assertFalse(backup.gold_trading(dt.datetime(2026, 12, 25, 10, tzinfo=ET)))   # Christmas

    def test_session_check_never_changes_the_grade(self):
        s = dt.datetime(2026, 12, 2, 8, tzinfo=ET)
        backup.bars = lambda: ("Coinbase", frame(s, [3570 - i for i in range(36)]), [])   # token fell ~1%
        chk = backup.session_check(s, s + dt.timedelta(hours=9), 0.004, "bullish", store.outcome)
        self.assertFalse(chk["same_result"])                    # Yahoo said win, the token says loss
        self.assertGreater(chk["gap"], 0.01)
        self.assertEqual(store.outcome("bullish", 0.004), "win")


class ProblemAgeing(unittest.TestCase):
    def setUp(self):
        self._pipe = dict(server.PIPE)
        server.PIPE.clear()

    def tearDown(self):
        server.PIPE.clear()
        server.PIPE.update(self._pipe)

    def test_same_step_working_again_resolves_it(self):
        server.pipeline_error("asia run", "not enough fresh data")
        server.pipeline_ok("ny")                               # another step: still open
        self.assertNotIn("resolved_at", server.PIPE["last_error"])
        server.pipeline_ok("asia")                             # the Asia call worked again
        self.assertIn("resolved_at", server.PIPE["last_error"])
        self.assertEqual(server.PIPE["last_error"]["where"], "asia run")   # the record is kept

    def test_named_checks(self):
        server.pipeline_error("levels check", "timeout")
        server.pipeline_ok("levels check")
        self.assertIn("resolved_at", server.PIPE["last_error"])


if __name__ == "__main__":
    unittest.main()
