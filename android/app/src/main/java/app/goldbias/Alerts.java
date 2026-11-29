package app.goldbias;

import java.util.ArrayList;
import java.util.List;

import org.json.JSONArray;
import org.json.JSONObject;

/**
 * Alerts the server publishes in state.alerts: {seq, key, at, kind, title, body}, newest first.
 * kind: call (new call) | result (graded) | problem (a call failed) | drift (accuracy slipping).
 * The phone shows any alert with a seq above the last one it showed, so new alert types need no app update.
 */
public final class Alerts {
    private Alerts() {}

    public static final class Alert {
        public final int seq;
        public final String kind, title, body;

        Alert(JSONObject o) {
            seq = o.optInt("seq", -1);
            kind = o.optString("kind", "");
            title = o.optString("title", "Gold Bias");
            body = o.optString("body", "");
        }
    }

    public static final class Result {
        public final List<Alert> fresh = new ArrayList<>();
        public int maxSeq = -1;
        public boolean newCall = false;
    }

    /** Alerts with seq above seenSeq, oldest first. */
    public static Result newSince(JSONObject state, int seenSeq) {
        Result r = new Result();
        JSONArray a = state.optJSONArray("alerts");
        if (a == null) return r;
        for (int i = a.length() - 1; i >= 0; i--) {
            JSONObject o = a.optJSONObject(i);
            if (o == null) continue;
            Alert al = new Alert(o);
            r.maxSeq = Math.max(r.maxSeq, al.seq);
            if (al.seq > seenSeq) {
                r.fresh.add(al);
                if ("call".equals(al.kind)) r.newCall = true;
            }
        }
        r.fresh.sort((x, y) -> Integer.compare(x.seq, y.seq));
        return r;
    }
}
