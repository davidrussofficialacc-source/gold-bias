"""Data quality: missing / stale / fallback inputs, refusing a call on too little data, thin sessions in
grading, and stale volatility in the range. No network."""
import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402

import data  # noqa: E402
import engine  # noqa: E402
import quality  # noqa: E402
import ranges  # noqa: E402
import store  # noqa: E402
from sessions import ET  # noqa: E402
from test_live_record import TempDB, at  # noqa: E402

NOW = dt.datetime(2026, 12, 1, 17, 30, tzinfo=ET)          # Tuesday, the 17:30 calls


def item(hours_old: float, **kw) -> dict:
    return {"last": 100.0, "time": (NOW - dt.timedelta(hours=hours_old)).isoformat(), **kw}


def snap(**overrides) -> dict:
    s = {k: item(0.3) for k in ("gold", "silver", "dxy", "tnx", "vix", "tip", "es")}
    s["real10"] = {"last": 2.0, "prev_close": 2.0, "fresh": True}
    for k, v in overrides.items():
        if v is None:
            s[k] = {"error": "download failed"}
        else:
            s[k] = v
    return s


def votes(*keys) -> list[dict]:
    return [{"key": k, "value": 0.5, "weight": 1.0} for k in keys]


ASIA = engine.PROFILES["asia"]
ALL_ASIA = ("dxy", "rates", "real", "vix", "equities", "news")


class Assess(unittest.TestCase):
    def test_everything_present_and_fresh(self):
        q = quality.assess(ASIA, votes(*ALL_ASIA), snap(), NOW, market_open=True)
        self.assertEqual((q["status"], q["weight_available"], q["missing"], q["stale"]), ("ok", 1.0, [], []))

    def test_missing_input_is_reported_not_hidden(self):
        q = quality.assess(ASIA, votes("dxy", "rates", "real", "equities"), snap(vix=None), NOW, True)
        self.assertEqual((q["status"], q["missing"], q["weight_available"]), ("degraded", ["vix"], 0.8))
        self.assertEqual(quality.describe(q), "missing VIX")

    def test_news_and_drift_are_optional(self):
        q = quality.assess(engine.PROFILES["overnight"], votes("dxy", "rates", "real"), snap(), NOW, True)
        self.assertEqual(q["status"], "ok")

    def test_stale_only_while_the_market_should_be_moving(self):
        s = snap(dxy=item(4.0))
        q_open = quality.assess(ASIA, votes(*ALL_ASIA), s, NOW, market_open=True)
        self.assertEqual((q_open["status"], q_open["stale"], q_open["ages_h"]["dxy"]), ("degraded", ["dxy"], 4.0))
        self.assertIn("stale dollar (4.0 h old)", quality.describe(q_open))
        self.assertEqual(quality.assess(ASIA, votes(*ALL_ASIA), s, NOW, market_open=False)["status"], "ok")
        # day-only markets get 100 h, which covers a weekend plus a holiday ...
        self.assertEqual(quality.assess(ASIA, votes(*ALL_ASIA), snap(tnx=item(88)), NOW, True)["status"], "ok")
        # ... but not a dead feed
        self.assertEqual(quality.assess(ASIA, votes(*ALL_ASIA), snap(tnx=item(130)), NOW, True)["stale"], ["rates"])

    def test_boundary_of_the_stale_limit(self):
        at_limit = quality.source_status(snap(gold=item(1.5)), "gold", NOW, True)[0]
        over = quality.source_status(snap(gold=item(1.51)), "gold", NOW, True)[0]
        self.assertEqual((at_limit, over), ("ok", "stale"))

    def test_real_yield_fallback_is_labelled(self):
        s = snap(real10={"last": 2.0, "fresh": False})
        q = quality.assess(ASIA, votes(*ALL_ASIA), s, NOW, True)
        self.assertEqual((q["status"], q["fallback"]), ("ok", ["real"]))

    def test_refuses_without_gold_or_with_too_little(self):
        self.assertEqual(quality.assess(ASIA, votes(*ALL_ASIA), snap(gold=None), NOW, True)["status"], "insufficient")
        self.assertEqual(quality.assess(ASIA, votes(*ALL_ASIA), snap(gold=item(3)), NOW, True)["status"], "insufficient")
        q = quality.assess(ASIA, votes("dxy", "rates"), snap(), NOW, True)           # 2 of 5 = 0.4
        self.assertEqual((q["status"], q["weight_available"]), ("insufficient", 0.4))
        q = quality.assess(ASIA, votes("dxy", "rates", "real"), snap(), NOW, True)   # 3 of 5 = 0.6
        self.assertEqual(q["status"], "degraded")

    def test_sunday_needs_the_tokens(self):
        sun = engine.PROFILES["sunday"]
        self.assertEqual(quality.assess(sun, votes("news"), snap(), NOW, False)["status"], "insufficient")
        self.assertEqual(quality.assess(sun, votes("tokens", "news"), snap(), NOW, False)["status"], "ok")


class ThinSessions(TempDB):
    def grade_with(self, bars: int):
        d = dt.date(2020, 1, 2)
        self.record(at(2020, 1, 2, 7, 45), day=d)
        store.price_at = lambda t, w, side="after": (2000.0, w) if side == "after" else (2010.0, w - dt.timedelta(minutes=15))
        store.bar_count = lambda t, s, e: bars
        store.grade_pending()
        return store.get("ny", d)["payload"]["grade"], store.alerts()[0]["body"]

    def test_full_session(self):
        g, body = self.grade_with(36)                                  # 9 h = 36 bars of 15 min
        self.assertEqual((g["bar_coverage"], g["thin"]), (1.0, False))
        self.assertNotIn("Thin session", body)

    def test_holiday_short_session_is_flagged(self):
        g, body = self.grade_with(20)                                  # early close: 20/36 = 0.56
        self.assertTrue(g["thin"])
        self.assertIn("Thin session", body)
        self.assertEqual(store.get("ny", dt.date(2020, 1, 2))["result"], "win")   # still graded, just flagged


class StaleVolatility(unittest.TestCase):
    def setUp(self):
        self.saved = (ranges._gvz_daily, ranges.live_k, data.now_et)
        ranges.live_k = lambda kind: (0.9, 60)
        data.now_et = lambda: NOW

    def tearDown(self):
        ranges._gvz_daily, ranges.live_k, data.now_et = self.saved

    def rng(self, last_day: str):
        ranges._gvz_daily = lambda: pd.Series([30.0], index=[pd.Timestamp(last_day)])
        return ranges.session_range("asia", 3600.0, {})

    def test_fresh_and_weekend_gvz_is_fine(self):
        self.assertFalse(self.rng("2026-11-30")["vol_stale"])         # yesterday
        self.assertFalse(self.rng("2026-11-27")["vol_stale"])         # Friday before a Tuesday: 4 days

    def test_old_gvz_is_flagged(self):
        r = self.rng("2026-11-20")
        self.assertTrue(r["vol_stale"])
        self.assertIn("older than usual", ranges.describe(r))


if __name__ == "__main__":
    unittest.main()
