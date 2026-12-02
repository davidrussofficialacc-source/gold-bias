"""Options-wall forward test (levels_test.py) and the TradingView script (server.pine_script)."""
import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402

import data  # noqa: E402
import levels_test as L  # noqa: E402
import server  # noqa: E402
import store  # noqa: E402
from sessions import ET  # noqa: E402
from test_live_record import TempDB, at  # noqa: E402


def bars(high, low, close):
    idx = pd.date_range("2026-12-01 08:00", periods=3, freq="15min", tz=ET)
    return pd.DataFrame({"Open": [3650.0] * 3, "High": [3650.0, high, 3650.0], "Low": [3650.0, low, 3650.0],
                         "Close": [3650.0, 3650.0, close]}, index=idx)


class WallRule(unittest.TestCase):
    def test_touch_and_hold(self):
        # call wall 3700 above an open of 3650: touched within 0.05% (3698.2) and closed below -> held
        self.assertEqual(L.test_level(3698.5, 3640, 3660, 3650, 3700), {"level": 3700, "side": "above", "touched": True, "held": True})
        self.assertFalse(L.test_level(3698.5, 3640, 3705, 3650, 3700)["held"])          # closed beyond it
        self.assertFalse(L.test_level(3690.0, 3640, 3660, 3650, 3700)["touched"])       # never got there
        # put wall below: touched, closed above -> held
        self.assertTrue(L.test_level(3660, 3601.5, 3640, 3650, 3600)["held"])
        self.assertFalse(L.test_level(3660, 3601.5, 3595, 3650, 3600)["held"])

    def test_touch_boundary(self):
        tol = 3650 * L.TOUCH                                                         # 1.825
        self.assertTrue(L.test_level(3700 - tol, 3640, 3660, 3650, 3700)["touched"])   # exactly at the tolerance
        self.assertFalse(L.test_level(3700 - tol - 0.01, 3640, 3660, 3650, 3700)["touched"])

    def test_decoys_stay_on_the_same_side(self):
        r = L.evaluate(bars(3702, 3640, 3660), 3650, {"call_wall": 3700, "put_wall": 3630}, half=40)
        self.assertEqual([w["name"] for w in r["walls"]], ["call_wall", "put_wall"])
        decoy_levels = sorted(d["level"] for d in r["decoys"])
        # call wall 3700 -> 3720 and 3680 (both above 3650); put wall 3630 -> 3610 only (3650 would sit on the open)
        self.assertEqual(decoy_levels, [3610.0, 3680.0, 3720.0])
        self.assertTrue(all(d["name"].endswith("decoy") for d in r["decoys"]))

    def test_summary(self):
        r1 = {"walls": [{"touched": True, "held": True}, {"touched": False}], "decoys": [{"touched": True, "held": False}]}
        r2 = {"walls": [{"touched": True, "held": False}], "decoys": [{"touched": True, "held": True}, {"touched": True, "held": True}]}
        s = L.summarise([r1, r2])
        self.assertEqual(s["walls"], {"touched": 2, "held": 1, "hold_rate": 0.5, "tested": 3})
        self.assertEqual(s["decoys"]["hold_rate"], round(2 / 3, 3))
        self.assertIsNone(L.evaluate(None, 3650, {"call_wall": 3700}, 40))


class GradedNYCallRecordsTheTest(TempDB):
    def test_level_test_saved_and_summarised(self):
        d = dt.date(2020, 1, 2)
        _, row = self.record(at(2020, 1, 2, 7, 45), day=d)
        with store._conn() as c:
            p = __import__("json").loads(c.execute("SELECT payload FROM calls WHERE id=?", (row["id"],)).fetchone()[0])
            p["levels"] = {"call_wall": 3700.0, "put_wall": 3600.0}
            c.execute("UPDATE calls SET payload=? WHERE id=?", (__import__("json").dumps(p), row["id"]))
        store.price_at = lambda t, w, side="after": (3650.0, w) if side == "after" else (3660.0, w)
        store.session_bars = lambda *a: bars(3699, 3640, 3660)
        store.grade_pending()
        lt = store.get("ny", d)["payload"]["level_test"]
        self.assertTrue(lt["walls"][0]["touched"] and lt["walls"][0]["held"])
        w = store.research_status()["walls"]
        self.assertEqual((w["collected"], w["needed"], w["result"]), (1, 30, None))   # too few to judge yet


class PineScript(unittest.TestCase):
    def setUp(self):
        import tempfile
        self._td = tempfile.TemporaryDirectory()
        self.tmp = self._td.name

    def tearDown(self):
        self._td.cleanup()

    LV = {"call_wall": 3699.4, "put_wall": 3644.2, "gamma_flip": 3565.8, "max_pain": 3633.2,
          "expected_move": 60.8, "gc_spot": 3674.6}

    def script(self, rng=None):
        return server.pine_script(self.LV, dt.datetime(2026, 11, 29, 9, 45, tzinfo=ET), rng)

    def test_every_level_has_one_switch_for_line_label_and_tag(self):
        s = self.script(("New York", {"hi": 3715.2, "lo": 3634.0}))
        self.assertTrue(s.startswith("//@version=6"))
        for var, sw in (("callW", "showWalls"), ("putW", "showWalls"), ("flip", "showFlip"), ("pain", "showPain"),
                        ("emHi", "showEM"), ("rngHi", "showRange"), ("rngLo", "showRange")):
            self.assertIn(f"plot({sw} and showLv ? {var}S : na", s)     # price tag follows the switch
            self.assertIn(f"if barstate.islast and {sw} and showLv\n    if na({var}Ln)", s)   # line only when on
            self.assertIn(f"{var}S = {var} + shift", s)                 # every level follows the chart shift
            self.assertIn(f'"{dict(callW="Call wall", putW="Put wall", flip="Gamma flip", pain="Max pain", emHi="EM high", rngHi="New York range high", rngLo="New York range low")[var]} " + str.tostring({var}S', s)
        # no half-working Style checkboxes: every plot is editable=false, so Inputs -> Show is the only switch
        plots = [ln for ln in s.splitlines() if ln.startswith("plot(")]
        self.assertTrue(plots and all("editable=false" in ln for ln in plots))
        self.assertNotIn("barstate.islastconfirmedhistory", s)          # the old floating labels
        self.assertNotIn("trackprice", s)                               # no lines painted over past bars
        # lines anchored to a real bar (a time inside a market closure made them collapse into a vertical stub)
        self.assertNotIn("xloc.bar_time", s)
        self.assertIn("startBar + 1", s)
        self.assertIn("xloc=xloc.bar_index, extend=extend.right", s)
        self.assertIn("table.new(position.top_right", s)                # age box fixed in the corner

    def test_close_levels_share_one_label(self):
        s = self.script(("New York", {"hi": 3715.2, "lo": 3634.0}))
        # put wall 3644.2, range low 3634.0 and max pain 3633.2 are within 0.3% (~11 pts): one stacked label
        block = s[s.index("var label lb"):]
        clusters = [b for b in block.split("var label lb")[1:]]
        stacked = [c for c in clusters if "Put wall" in c]
        self.assertEqual(len(stacked), 1)
        self.assertIn("Max pain", stacked[0])
        self.assertIn("New York range low", stacked[0])
        self.assertIn('"\\n"', stacked[0])                               # lines separated inside the label
        self.assertNotIn("Put wall", "".join(c for c in clusters if c is not stacked[0]))

    def test_no_session_range_when_none(self):
        s = self.script()
        self.assertNotIn("showRange", s)
        self.assertIn('input.float(3699.4, "Call wall"', s)

    def test_untested_levels_dashed_tested_range_solid(self):
        s = self.script(("New York", {"hi": 3715.2, "lo": 3634.0}))
        line_of = lambda var: next(ln for ln in s.splitlines() if f"{var}Ln := line.new(" in ln)
        for var in ("callW", "putW", "flip", "pain", "emHi"):
            self.assertIn("style=line.style_dashed", line_of(var))
        for var in ("rngHi", "rngLo"):
            self.assertIn("style=line.style_solid", line_of(var))
        self.assertIn('" (" + pctFrom(callWS) + ")"', s)                # distance from price on the label

    def test_shift_to_spot_charts(self):
        s = self.script()
        self.assertIn("REF = 3674.6", s)                                # the app's futures price at generation
        self.assertIn('refPx = request.security(syminfo.tickerid, "15", priceAt(gen))', s)
        self.assertIn('shift = basis == "Off" ? 0.0 : basis == "Manual" ? manualShift : na(refPx) ? 0.0 : refPx - REF', s)
        self.assertIn("this chart isn't gold", s)                       # warning instead of misplaced lines

    def test_sessions_from_the_chart(self):
        s = self.script()
        self.assertIn('"0800-1700:1234567", "America/New_York"', s)     # NY as in sessions.py
        self.assertIn('"1800-0800:1234567", "America/New_York"', s)     # overnight
        self.assertIn('"1800-0200:1234567", "America/New_York"', s)     # Asia
        self.assertIn('"0200-0800:1234567", "America/New_York"', s)     # London, shown for orientation only
        self.assertIn('"London open " + str.tostring(open, "#.0") + " · no call"', s)
        self.assertIn("open * 1.001", s)                                # flat band = grading rule v1
        self.assertEqual(server.store.GRADING["flat_band"], 0.001)

    def test_calls_in_corner_box(self):
        mk = lambda kind, lean, s, e: {"kind": kind, "label": server.store.LABELS[kind], "lean": lean,
                                       "text": 'low conviction · backtest 58% in-sample', "start": s, "end": e, "ref": s}
        t = lambda d, h: dt.datetime(2026, 11, d, h, tzinfo=ET)
        calls = [mk("sunday", "bullish", t(27, 17), t(29, 19)), mk("ny", "bearish", t(30, 8), t(30, 17))]
        s = server.pine_script(self.LV, dt.datetime(2026, 11, 29, 9, 45, tzinfo=ET), None, calls)
        self.assertIn(f"c1S = {int(t(30, 8).timestamp() * 1000)}", s)
        self.assertIn('callRow("New York", "BEARISH ↘", -1, "low conviction · backtest 58% in-sample", c1S, c1E, c1o, c1l, true)', s)
        self.assertIn('c0o, c0l, false)', s)                            # Sunday gap: no "so far" (market shut)
        self.assertIn("table.new(position.top_right, 1, 4)", s)          # age + 2 calls + warning row

    def test_pine_calls_window(self):
        now = dt.datetime(2026, 11, 30, 9, 0, tzinfo=ET)
        rows = {"ny": {"start": "2026-11-30T08:00:00-05:00", "end": "2026-11-30T17:00:00-05:00", "lean": "bullish",
                       "created": "2026-11-30T07:36:00-05:00", "payload": {"meta": {"official": True}}},
                "asia": {"start": "2026-11-29T18:00:00-05:00", "end": "2026-11-30T02:00:00-05:00", "lean": "neutral",
                         "created": "2026-11-29T17:31:00-05:00", "payload": {}},
                "sunday": {"start": "2026-11-20T17:00:00-05:00", "end": "2026-11-22T19:00:00-05:00", "lean": "bearish",
                           "created": "2026-11-22T17:16:00-05:00", "payload": {}}}
        orig = server.store.latest
        server.store.latest = lambda k: rows.get(k)
        try:
            got = server.pine_calls(now)
        finally:
            server.store.latest = orig
        self.assertEqual([c["kind"] for c in got], ["asia", "ny"])     # last week's Sunday gap dropped (>12 h)
        self.assertEqual(got[1]["ref"].hour, 8)                         # graded from the 08:00 open
        self.assertIn("factors roughly cancel out", got[0]["text"])

    def test_script_without_options_levels(self):
        s = server.pine_script({"gc_spot": 3655.4, "unavailable": "no open interest"},
                               dt.datetime(2026, 12, 2, 5, 53, tzinfo=ET), ("Overnight", {"hi": 3677.3, "lo": 3586.7}))
        self.assertNotIn("Call wall", s)
        self.assertIn("Overnight range high", s)                        # the tested range is still drawn
        self.assertIn("no options levels", s)

    def test_blank_open_interest_gives_no_levels(self):
        """Yahoo blanked GLD open interest on 2026-12-02 and junk walls (both 6301, gold 3655) came out."""
        import pandas as pd
        def chain(oi_near):
            strikes = [300 + i for i in range(60)] + [570]
            oi = [oi_near] * 60 + [50]
            df = pd.DataFrame({"strike": strikes, "openInterest": oi, "impliedVolatility": [0.2] * 61,
                               "bid": [1.0] * 61, "ask": [1.2] * 61, "lastPrice": [1.1] * 61})
            return type("C", (), {"calls": df, "puts": df.copy()})()
        class Tk:
            def __init__(self, oi): self.oi, self.options = oi, ["2026-12-03", "2026-12-04"]
            def option_chain(self, e): return chain(self.oi)
        snap = {"gld": {"last": 330.6}, "gold": {"last": 3655.4}}
        orig = (data.snapshot, data.yf.Ticker, data.LEVELS_GOOD)
        try:
            data.snapshot = lambda: snap
            data.LEVELS_GOOD = Path(self.tmp) / "levels_good.json"    # no saved set: the blank day gives no levels
            for oi, ok in ((0, False), (500, True)):
                data._cache.pop("levels", None)
                data.yf.Ticker = lambda t, oi=oi: Tk(oi)
                lv = data.gold_levels()
                self.assertEqual(not lv.get("error"), ok, lv)
                if ok:
                    self.assertGreater(lv["call_wall"], lv["gc_spot"])
                    self.assertLess(lv["put_wall"], lv["gc_spot"])
                else:
                    self.assertEqual(lv["gc_spot"], 3655.4)
        finally:
            data.snapshot, data.yf.Ticker, data.LEVELS_GOOD = orig
            data._cache.pop("levels", None)

    def test_last_good_levels_carried_until_the_next_session(self):
        orig = data.LEVELS_GOOD
        data.LEVELS_GOOD = Path(self.tmp) / "levels_good.json"
        t = lambda d, h, m=0: dt.datetime(2026, 12, d, h, m, tzinfo=ET)
        good = {"call_wall": 3725.9, "put_wall": 3559.1, "gc_spot": 3640.0}
        blank = {"error": "no open interest", "gc_spot": 3655.4}
        try:
            data._levels_fallback(good, t(1, 15, 30))                    # Tue 15:30: a good set is saved
            lv = data._levels_fallback(blank, t(2, 7, 35))               # Wed 07:35, before the open: carried
            self.assertEqual((lv["call_wall"], lv["gc_spot"]), (3725.9, 3655.4))
            self.assertEqual(lv["carried_from"], t(1, 15, 30).isoformat())
            self.assertIn("error", data._levels_fallback(blank, t(3, 7, 35)))   # Thu: Wednesday's session passed
            data._levels_fallback(good, t(4, 12))                        # Fri midday
            self.assertNotIn("error", data._levels_fallback(blank, t(7, 7, 35)))  # Mon morning: Friday's still current
            self.assertEqual(data.last_us_close(t(7, 7, 35)), t(4, 16))
        finally:
            data.LEVELS_GOOD = orig

    def test_balanced_blocks(self):
        s = self.script(("Asia", {"hi": 1.0, "lo": 0.5}))
        self.assertEqual(s.count("("), s.count(")"))
        for line in s.splitlines():                                     # Pine indents with 4 spaces
            lead = len(line) - len(line.lstrip(" "))
            self.assertEqual(lead % 4, 0, line)


if __name__ == "__main__":
    unittest.main()
