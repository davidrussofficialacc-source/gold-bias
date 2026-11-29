"""Bad-price checks (data.clean_bars): nothing impossible gets through, and nothing valid is lost."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import data  # noqa: E402
from data import ET  # noqa: E402


def frame(rows, times=None):
    idx = pd.DatetimeIndex(times or pd.date_range("2026-12-01 08:00", periods=len(rows), freq="15min", tz=ET))
    return pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"], index=idx)


GOOD = [3650.0, 3655.0, 3645.0, 3652.0]


class CleanBars(unittest.TestCase):
    def test_valid_bars_untouched(self):
        h, r = data.clean_bars(frame([GOOD, GOOD, GOOD]))
        self.assertEqual(len(h), 3)
        self.assertEqual((r["duplicates"], r["invalid"]), (0, 0))

    def test_impossible_values_dropped(self):
        rows = [GOOD,
                [0.0, 3655, 3645, 3652],             # zero open
                [3650, 3655, 3645, -1.0],            # negative close
                [3650, np.nan, 3645, 3652],          # missing high
                [3650, np.inf, 3645, 3652],          # infinite
                [3650, 3640, 3645, 3642],            # high below low
                [3650, 3655, 3645, 3670],            # close above the high
                [3630, 3655, 3645, 3650],            # open below the low
                GOOD]
        h, r = data.clean_bars(frame(rows))
        self.assertEqual(len(h), 2)
        self.assertEqual(r["invalid"], 7)

    def test_duplicates_and_order(self):
        t = pd.DatetimeIndex([pd.Timestamp("2026-12-01 08:15", tz=ET), pd.Timestamp("2026-12-01 08:00", tz=ET),
                              pd.Timestamp("2026-12-01 08:15", tz=ET)])
        h, r = data.clean_bars(frame([[1, 2, 1, 1.5], GOOD, [3651, 3656, 3646, 3653]], list(t)))
        self.assertTrue(h.index.is_monotonic_increasing)
        self.assertEqual(r["duplicates"], 1)
        self.assertTrue(r["out_of_order"])
        self.assertEqual(float(h["Close"].iloc[-1]), 3653.0)      # the later copy of a duplicate is kept

    def test_tiny_rounding_is_not_an_error(self):
        h, r = data.clean_bars(frame([[3650.0, 3655.0, 3645.0, 3655.0000001]]))
        self.assertEqual((len(h), r["invalid"]), (1, 0))


if __name__ == "__main__":
    unittest.main()
