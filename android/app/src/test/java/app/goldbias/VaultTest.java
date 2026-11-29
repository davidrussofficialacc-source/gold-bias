package app.goldbias;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertTrue;
import static org.junit.Assert.fail;

import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.time.ZonedDateTime;
import java.util.List;

import org.json.JSONObject;
import org.junit.Test;

/** state.enc was made by vault.py with the password "test-password". */
public class VaultTest {
    private static String fixture() throws Exception {
        try (InputStream in = VaultTest.class.getClassLoader().getResourceAsStream("state.enc")) {
            return new String(in.readAllBytes(), StandardCharsets.UTF_8);
        }
    }

    @Test
    public void decryptsWhatThePythonSidePublishes() throws Exception {
        JSONObject s = new JSONObject(Vault.decryptString(fixture(), "test-password"));
        assertEquals(2, Calls.maxId(s));
        List<Calls.Call> fresh = Calls.newSince(s, 1);
        assertEquals(1, fresh.size());
        assertEquals("New York call: BEARISH", fresh.get(0).title());
        assertEquals("61% in backtest (in-sample) · 08:20 to 17:00 ET", fresh.get(0).body());
        assertEquals(2, Calls.newSince(s, 0).size());
        assertEquals("Overnight call: BULLISH", Calls.newSince(s, 0).get(0).title());
    }

    @Test
    public void wrongPasswordFails() throws Exception {
        try {
            Vault.decrypt(fixture(), "nope");
            fail("should not decrypt");
        } catch (javax.crypto.AEADBadTagException expected) {
        }
    }

    @Test
    public void alertsAboveTheLastSeenOneAreNew() throws Exception {
        JSONObject s = new JSONObject("{\"alerts\":[" +
            "{\"seq\":7,\"kind\":\"result\",\"title\":\"New York call: WIN +0.40%\",\"body\":\"b\"}," +
            "{\"seq\":6,\"kind\":\"call\",\"title\":\"Asia call: BULLISH\",\"body\":\"b\"}," +
            "{\"seq\":5,\"kind\":\"call\",\"title\":\"old\",\"body\":\"b\"}]}");
        Alerts.Result r = Alerts.newSince(s, 5);
        assertEquals(7, r.maxSeq);
        assertEquals(2, r.fresh.size());
        assertEquals(6, r.fresh.get(0).seq);          // oldest first
        assertTrue(r.newCall);
        assertEquals(0, Alerts.newSince(s, 7).fresh.size());
        assertTrue(!Alerts.newSince(s, 6).newCall);   // only a result is new
    }

    @Test
    public void watchdogKnowsWhichCallEachSlotExpects() {
        assertEquals("New York", Schedule.expected(ZonedDateTime.of(2026, 11, 30, 7, 48, 0, 0, Schedule.NY)));
        assertEquals("", Schedule.expected(ZonedDateTime.of(2026, 11, 29, 7, 48, 0, 0, Schedule.NY)));     // Sunday
        assertEquals("Sunday gap preview", Schedule.expected(ZonedDateTime.of(2026, 11, 29, 10, 3, 0, 0, Schedule.NY)));
        assertEquals("overnight / Asia", Schedule.expected(ZonedDateTime.of(2026, 12, 1, 17, 33, 0, 0, Schedule.NY)));
        assertEquals("", Schedule.expected(ZonedDateTime.of(2026, 12, 4, 17, 33, 0, 0, Schedule.NY)));     // Friday
        assertEquals("", Schedule.expected(ZonedDateTime.of(2026, 12, 1, 10, 3, 0, 0, Schedule.NY)));      // weekday 10:03
    }

    @Test
    public void eachAlertKindHasItsChannel() {
        assertEquals("calls", Checker.channelFor("call"));
        assertEquals("results", Checker.channelFor("result"));
        assertEquals("results", Checker.channelFor("report"));
        assertEquals("warnings", Checker.channelFor("problem"));
        assertEquals("warnings", Checker.channelFor("drift"));
        assertEquals("market", Checker.channelFor("touch"));
        assertEquals("market", Checker.channelFor("release"));
        assertEquals("market", Checker.channelFor("levels"));
        assertEquals("market", Checker.channelFor("break"));
        assertEquals("market", Checker.channelFor("price"));
        assertEquals("checkpoints", Checker.channelFor("checkpoint"));
        assertEquals("calls", Checker.channelFor("something-new"));     // unknown kinds still notify
        assertEquals("calls", Checker.channelFor(null));
        for (String[] c : Checker.CHANNELS) assertEquals(4, c.length);
    }

    @Test
    public void holidaySlotsAreQuiet() throws Exception {
        assertEquals("2026-12-25|ny", Schedule.quietKey("2026-12-25", "New York"));
        assertEquals("2026-12-24|evening", Schedule.quietKey("2026-12-24", "overnight / Asia"));
        assertEquals("2026-12-27|evening", Schedule.quietKey("2026-12-27", "overnight / Asia / Sunday gap"));
        assertEquals("2026-12-27|sunday", Schedule.quietKey("2026-12-27", "Sunday gap preview"));
        assertEquals("", Schedule.quietKey("2026-12-01", ""));
        assertEquals("", Schedule.quietKey(null, "New York"));
        String list = Checker.quietList(new org.json.JSONObject("{\"quiet_slots\":[\"2026-12-24|evening\",\"2026-12-25|ny\"]}"));
        assertTrue(list.contains("|2026-12-25|ny|"));
        assertTrue(list.contains("|2026-12-24|evening|"));
        assertTrue(!list.contains("|2026-12-24|ny|"));
        assertEquals("|", Checker.quietList(new org.json.JSONObject("{}")));
    }

    @Test
    public void slotsSkipSaturdayAndFollowNewYorkTime() {
        // Saturday 12:00 ET -> Sunday 07:48 ET
        ZonedDateTime sat = ZonedDateTime.of(2026, 11, 28, 12, 0, 0, 0, Schedule.NY);
        ZonedDateTime n = Schedule.nextSlot(sat);
        assertEquals(java.time.DayOfWeek.SUNDAY, n.getDayOfWeek());
        assertEquals(7, n.getHour());
        // Monday 08:00 ET -> Monday 10:03 ET
        ZonedDateTime mon = ZonedDateTime.of(2026, 11, 30, 8, 0, 0, 0, Schedule.NY);
        ZonedDateTime m = Schedule.nextSlot(mon);
        assertEquals(10, m.getHour());
        assertEquals(3, m.getMinute());
        assertTrue(m.isAfter(mon));
    }
}
