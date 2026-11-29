package app.goldbias;

import static org.junit.Assert.assertEquals;

import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.Test;

public class WidgetDataTest {

    private static JSONObject call(String kind, String lean, String start, String end) throws Exception {
        return new JSONObject().put("kind", kind).put("lean", lean).put("start", start).put("end", end)
                .put("result", "").put("hit", 0.59).put("half", 40.5);
    }

    private static JSONArray week() throws Exception {
        return new JSONArray()
                .put(call("ny", "bearish", "2026-11-30T08:20:00-05:00", "2026-11-30T17:00:00-05:00"))
                .put(call("overnight", "bullish", "2026-11-29T18:00:00-05:00", "2026-11-30T08:00:00-05:00"))
                .put(call("asia", "bullish", "2026-11-29T18:00:00-05:00", "2026-11-30T02:00:00-05:00"))
                .put(call("sunday", "neutral", "2026-11-27T17:00:00-05:00", "2026-11-29T19:00:00-05:00"));
    }

    private static long at(String iso) {
        return WidgetData.ms(iso);
    }

    @Test
    public void featuresTheLiveCallEndingSoonest() throws Exception {
        JSONArray w = week();
        assertEquals("sunday", w.getJSONObject(WidgetData.focus(w, at("2026-11-29T12:00:00-05:00"))).getString("kind"));
        assertEquals("sunday", w.getJSONObject(WidgetData.focus(w, at("2026-11-29T18:30:00-05:00"))).getString("kind"));
        assertEquals("asia", w.getJSONObject(WidgetData.focus(w, at("2026-11-29T20:00:00-05:00"))).getString("kind"));
        assertEquals("overnight", w.getJSONObject(WidgetData.focus(w, at("2026-11-30T03:00:00-05:00"))).getString("kind"));
    }

    @Test
    public void betweenSessionsShowsTheNextThenTheLast() throws Exception {
        JSONArray w = week();
        // 08:10: overnight ended at 08:00, NY starts 08:20
        assertEquals("ny", w.getJSONObject(WidgetData.focus(w, at("2026-11-30T08:10:00-05:00"))).getString("kind"));
        // 17:10: everything has ended; the most recent is NY
        assertEquals("ny", w.getJSONObject(WidgetData.focus(w, at("2026-11-30T17:10:00-05:00"))).getString("kind"));
        assertEquals(-1, WidgetData.focus(new JSONArray(), at("2026-11-30T17:10:00-05:00")));
    }

    @Test
    public void textLines() throws Exception {
        JSONArray w = week();
        JSONObject asia = w.getJSONObject(2);
        assertEquals("Backtest 59% (in-sample) · range ±41", WidgetData.detail(asia));
        assertEquals("live · until 02:00 ET", WidgetData.status(asia, at("2026-11-29T20:00:00-05:00")));
        assertEquals("starts 18:00 ET", WidgetData.status(asia, at("2026-11-29T17:40:00-05:00")));
        assertEquals("No clear lean · range ±41", WidgetData.detail(w.getJSONObject(3)));
        assertEquals("NY ▼  ·  Overnight ▲  ·  Sunday –", WidgetData.others(w, 2));
    }

    @Test
    public void extractsFromPublishedState() throws Exception {
        JSONObject state = new JSONObject().put("now", "2026-11-29T05:48:00-05:00").put("calls", new JSONObject()
                .put("asia", new JSONObject().put("id", 5).put("lean", "bullish").put("start", "s").put("end", "e")
                        .put("result", JSONObject.NULL)
                        .put("payload", new JSONObject()
                                .put("combined", new JSONObject().put("tested", new JSONObject().put("hit", 0.586)))
                                .put("range", new JSONObject().put("half", 40.5))))
                .put("sunday", new JSONObject().put("id", 4).put("lean", "neutral").put("start", "s").put("end", "e")
                        .put("result", "win").put("payload", new JSONObject())));
        JSONObject x = WidgetData.extract(state);
        JSONArray c = x.getJSONArray("calls");
        assertEquals(2, c.length());
        assertEquals("asia", c.getJSONObject(0).getString("kind"));
        assertEquals("", c.getJSONObject(0).getString("result"));
        assertEquals(0.586, c.getJSONObject(0).getDouble("hit"), 1e-9);
        assertEquals(-1, c.getJSONObject(1).getDouble("half"), 1e-9);
        assertEquals("win", c.getJSONObject(1).getString("result"));
    }
}
