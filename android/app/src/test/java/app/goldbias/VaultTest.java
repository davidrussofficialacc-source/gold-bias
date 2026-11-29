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
        assertEquals("61% right in testing · 08:20 to 17:00 ET", fresh.get(0).body());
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
