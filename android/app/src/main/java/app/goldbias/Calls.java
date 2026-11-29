package app.goldbias;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

import org.json.JSONObject;

/** Finds calls in the published state that are newer than the last one the phone was told about. */
public final class Calls {
    private Calls() {}

    public static final String[] KINDS = {"ny", "overnight", "asia", "sunday"};

    public static final class Call {
        public final int id;
        public final String kind, lean, start, end;
        public final double confidence;

        Call(JSONObject o) {
            id = o.optInt("id", -1);
            kind = o.optString("kind", "");
            lean = o.optString("lean", "neutral");
            start = o.optString("start", "");
            end = o.optString("end", "");
            confidence = o.optDouble("confidence", 0);
        }

        public String label() {
            switch (kind) {
                case "ny": return "New York call";
                case "overnight": return "Overnight call";
                case "asia": return "Asia call";
                case "sunday": return "Sunday gap call";
                default: return "Gold call";
            }
        }

        public String title() {
            return label() + ": " + lean.toUpperCase(Locale.US);
        }

        /** e.g. "72% in backtest (in-sample) · 18:00 to 08:00 ET". confidence = the call type's historical
         *  hit rate on the data the model was chosen on: not a probability for this call. */
        public String body() {
            String s = Math.round(confidence * 100) + "% in backtest (in-sample)";
            String a = hhmm(start), b = hhmm(end);
            if (!a.isEmpty() && !b.isEmpty()) s += " · " + a + " to " + b + " ET";
            return s;
        }

        private static String hhmm(String iso) {
            int t = iso.indexOf('T');
            return t >= 0 && iso.length() >= t + 6 ? iso.substring(t + 1, t + 6) : "";
        }
    }

    public static List<Call> all(JSONObject state) {
        List<Call> out = new ArrayList<>();
        JSONObject calls = state.optJSONObject("calls");
        if (calls == null) return out;
        for (String k : KINDS) {
            JSONObject o = calls.optJSONObject(k);
            if (o != null && o.optInt("id", -1) >= 0) out.add(new Call(o));
        }
        return out;
    }

    public static int maxId(JSONObject state) {
        int m = -1;
        for (Call c : all(state)) m = Math.max(m, c.id);
        return m;
    }

    /** Calls with an id above seenId, oldest first. */
    public static List<Call> newSince(JSONObject state, int seenId) {
        List<Call> out = new ArrayList<>();
        for (Call c : all(state)) if (c.id > seenId) out.add(c);
        out.sort((x, y) -> Integer.compare(x.id, y.id));
        return out;
    }
}
