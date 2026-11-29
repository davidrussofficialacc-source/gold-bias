package app.goldbias;

import java.time.OffsetDateTime;
import java.util.Locale;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** What the home-screen widget shows, kept free of Android classes so it can be unit-tested. */
final class WidgetData {
    private WidgetData() {}

    /** The few fields the widget needs from the decrypted state (saved in prefs after each check). */
    static JSONObject extract(JSONObject state) throws JSONException {
        JSONArray arr = new JSONArray();
        JSONObject calls = state.optJSONObject("calls");
        if (calls != null) {
            for (String k : Calls.KINDS) {
                JSONObject o = calls.optJSONObject(k);
                if (o == null) continue;
                JSONObject p = o.optJSONObject("payload");
                JSONObject comb = p == null ? null : p.optJSONObject("combined");
                JSONObject t = comb == null ? null : comb.optJSONObject("tested");
                JSONObject r = p == null ? null : p.optJSONObject("range");
                arr.put(new JSONObject()
                        .put("kind", k)
                        .put("lean", o.optString("lean", "neutral"))
                        .put("start", o.optString("start", ""))
                        .put("end", o.optString("end", ""))
                        .put("result", o.isNull("result") ? "" : o.optString("result", ""))
                        .put("hit", t == null ? -1 : t.optDouble("hit", -1))
                        .put("half", r == null ? -1 : r.optDouble("half", -1))
                        .put("lo", r == null ? -1 : r.optDouble("lo", -1))
                        .put("hi", r == null ? -1 : r.optDouble("hi", -1)));
            }
        }
        return new JSONObject().put("calls", arr).put("now", state.optString("now", ""));
    }

    static long ms(String iso) {
        try {
            return OffsetDateTime.parse(iso).toInstant().toEpochMilli();
        } catch (Exception e) {
            return -1;
        }
    }

    /** Which call to feature: the live one ending soonest (Asia before overnight), else the next to start,
     *  else the one that ended last. -1 if there are none. */
    static int focus(JSONArray calls, long now) {
        int best = -1;
        long bestEnd = Long.MAX_VALUE;
        for (int i = 0; i < calls.length(); i++) {
            long s = ms(calls.optJSONObject(i).optString("start")), e = ms(calls.optJSONObject(i).optString("end"));
            if (s >= 0 && s <= now && now < e && e < bestEnd) { best = i; bestEnd = e; }
        }
        if (best >= 0) return best;
        long bestStart = Long.MAX_VALUE;
        for (int i = 0; i < calls.length(); i++) {
            long s = ms(calls.optJSONObject(i).optString("start")), e = ms(calls.optJSONObject(i).optString("end"));
            if (s > now && (s < bestStart || (s == bestStart && e < bestEnd))) { best = i; bestStart = s; bestEnd = e; }
        }
        if (best >= 0) return best;
        long last = Long.MIN_VALUE;
        for (int i = 0; i < calls.length(); i++) {
            long e = ms(calls.optJSONObject(i).optString("end"));
            if (e > last) { best = i; last = e; }
        }
        return best;
    }

    static String name(String kind) {
        switch (kind) {
            case "ny": return "NEW YORK";
            case "overnight": return "OVERNIGHT";
            case "asia": return "ASIA";
            case "sunday": return "SUNDAY GAP";
            default: return kind.toUpperCase(Locale.US);
        }
    }

    static String shortName(String kind) {
        switch (kind) {
            case "ny": return "NY";
            case "overnight": return "Overnight";
            case "asia": return "Asia";
            case "sunday": return "Sunday";
            default: return kind;
        }
    }

    static String hhmm(String iso) {
        int t = iso.indexOf('T');
        return t >= 0 && iso.length() >= t + 6 ? iso.substring(t + 1, t + 6) : "";
    }

    /** "3h 12m" / "45m" (the widget redraws every check, so this is accurate to a few minutes). */
    static String left(long ms) {
        long m = Math.max(0, ms / 60000);
        return m >= 60 ? (m / 60) + "h " + (m % 60) + "m" : m + "m";
    }

    static String status(JSONObject c, long now) {
        long s = ms(c.optString("start")), e = ms(c.optString("end"));
        if (s <= now && now < e) return "live · " + left(e - now) + " left";
        if (now < s) return s - now < 12 * 3600000L ? "starts in " + left(s - now) : "starts " + hhmm(c.optString("start")) + " ET";
        String r = c.optString("result", "");
        return r.isEmpty() ? "ended · grading" : "ended · " + r.toUpperCase(Locale.US);
    }

    static String detail(JSONObject c) {
        double hit = c.optDouble("hit", -1), half = c.optDouble("half", -1);
        String s = "neutral".equals(c.optString("lean")) ? "No clear lean"
                : hit >= 0 ? "Backtest " + Math.round(hit * 100) + "% (in-sample)" : "Not backtested";
        if (half > 0) s += " · range ±" + Math.round(half);
        return s;
    }

    /** "Range 3,634–3,715 · ends 02:00 ET", or "" when the call has no range (Sunday gap). */
    static String range(JSONObject c) {
        double lo = c.optDouble("lo", -1), hi = c.optDouble("hi", -1);
        String end = hhmm(c.optString("end"));
        if (lo <= 0 || hi <= 0) return end.isEmpty() ? "" : "Ends " + end + " ET";
        return String.format(Locale.US, "Range %,.0f–%,.0f", lo, hi) + (end.isEmpty() ? "" : " · ends " + end + " ET");
    }

    static String arrow(String lean) {
        return "bullish".equals(lean) ? "▲" : "bearish".equals(lean) ? "▼" : "–";
    }

    /** e.g. "NY ▼  ·  Overnight ▲  ·  Sunday –" for the calls not featured. */
    static String others(JSONArray calls, int skip) {
        StringBuilder b = new StringBuilder();
        for (int i = 0; i < calls.length(); i++) {
            if (i == skip) continue;
            JSONObject c = calls.optJSONObject(i);
            if (b.length() > 0) b.append("  ·  ");
            b.append(shortName(c.optString("kind"))).append(' ').append(arrow(c.optString("lean")));
        }
        return b.toString();
    }

    static int color(String lean) {
        return "bullish".equals(lean) ? 0xFF34C48B : "bearish".equals(lean) ? 0xFFF0605A : 0xFFA2A6AE;
    }
}
