package app.goldbias;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.util.Log;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.List;

import org.json.JSONObject;

/** Downloads the published state, and posts a notification for every call made since the last check. */
public final class Checker {
    private Checker() {}

    static final String TAG = "GoldBias";
    static final String SITE = "https://davidrussofficialacc-source.github.io/gold-bias/";
    static final String CHANNEL = "calls";

    static SharedPreferences prefs(Context c) {
        return c.getSharedPreferences("goldbias", Context.MODE_PRIVATE);
    }

    // ---- The saved password is sealed with an AES key that lives in the Android Keystore (hardware-backed
    // on most phones and never leaves it), so the app's storage only holds ciphertext. If the Keystore is
    // unavailable the old plain storage is used, so notifications keep working. (AUDIT_REPORT X6)
    static final String KS_ALIAS = "goldbias_pw";

    private static javax.crypto.SecretKey ksKey() throws Exception {
        java.security.KeyStore ks = java.security.KeyStore.getInstance("AndroidKeyStore");
        ks.load(null);
        if (!ks.containsAlias(KS_ALIAS)) {
            javax.crypto.KeyGenerator kg = javax.crypto.KeyGenerator.getInstance(
                    android.security.keystore.KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
            kg.init(new android.security.keystore.KeyGenParameterSpec.Builder(KS_ALIAS,
                    android.security.keystore.KeyProperties.PURPOSE_ENCRYPT | android.security.keystore.KeyProperties.PURPOSE_DECRYPT)
                    .setBlockModes(android.security.keystore.KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(android.security.keystore.KeyProperties.ENCRYPTION_PADDING_NONE)
                    .setKeySize(256).build());
            kg.generateKey();
        }
        return ((java.security.KeyStore.SecretKeyEntry) ks.getEntry(KS_ALIAS, null)).getSecretKey();
    }

    static String seal(String plain) throws Exception {
        javax.crypto.Cipher c = javax.crypto.Cipher.getInstance("AES/GCM/NoPadding");
        c.init(javax.crypto.Cipher.ENCRYPT_MODE, ksKey());
        java.util.Base64.Encoder b = java.util.Base64.getEncoder();
        return b.encodeToString(c.getIV()) + ":" + b.encodeToString(c.doFinal(plain.getBytes(StandardCharsets.UTF_8)));
    }

    static String unseal(String sealed) throws Exception {
        String[] parts = sealed.split(":", 2);
        java.util.Base64.Decoder b = java.util.Base64.getDecoder();
        javax.crypto.Cipher c = javax.crypto.Cipher.getInstance("AES/GCM/NoPadding");
        c.init(javax.crypto.Cipher.DECRYPT_MODE, ksKey(), new javax.crypto.spec.GCMParameterSpec(128, b.decode(parts[0])));
        return new String(c.doFinal(b.decode(parts[1])), StandardCharsets.UTF_8);
    }

    /** For the emulator test: seal and unseal a dummy value. */
    static String keystoreSelfTest() {
        try {
            return "selftest-value".equals(unseal(seal("selftest-value"))) ? "ok" : "mismatch";
        } catch (Exception e) {
            return "failed: " + e;
        }
    }

    static String getPassword(Context ctx) {
        SharedPreferences p = prefs(ctx);
        String sealed = p.getString("pw_sealed", null);
        if (sealed != null) {
            try {
                return unseal(sealed);
            } catch (Exception e) {
                // Key lost (e.g. app data restored to another phone): forget it; the app asks again on next open.
                Log.w(TAG, "saved password can't be unsealed; waiting for the app to be unlocked again");
                p.edit().remove("pw_sealed").apply();
                return null;
            }
        }
        String plain = p.getString("pw", null);           // saved by an older version: move it into the Keystore
        if (plain != null) {
            try {
                p.edit().putString("pw_sealed", seal(plain)).remove("pw").apply();
            } catch (Exception e) {
                Log.w(TAG, "Keystore unavailable, password stays in app storage: " + e);
            }
        }
        return plain;
    }

    static void savePassword(Context c, String pw) {
        if (pw == null || pw.isEmpty()) return;
        SharedPreferences p = prefs(c);
        if (pw.equals(getPassword(c))) return;
        // New password: forget the cached state so the next check decrypts fresh.
        try {
            p.edit().putString("pw_sealed", seal(pw)).remove("pw").remove("fp").apply();
        } catch (Exception e) {
            Log.w(TAG, "Keystore unavailable, password kept in app storage: " + e);
            p.edit().putString("pw", pw).remove("pw_sealed").remove("fp").apply();
        }
    }

    /** Returns true when at least one new call was found (and notified). */
    static boolean check(Context ctx) {
        try {
            return checkNow(ctx);
        } finally {
            Widget.render(ctx);          // the featured call can change with the clock, not only with new data
        }
    }

    private static synchronized boolean checkNow(Context ctx) {
        SharedPreferences p = prefs(ctx);
        String pw = getPassword(ctx);
        if (pw == null) return false;
        try {
            // After an update that added the widget, read the current state once even if it isn't new.
            String have = p.contains("widget") ? p.getString("fp", null) : null;
            String blob = fetchState(have);
            if (blob == null) return false;                          // Cloudflare says: nothing new
            String fp = Vault.fingerprint(blob);
            if (fp.equals(have)) return false;                       // nothing published since last time

            JSONObject state;
            try {
                state = new JSONObject(Vault.decryptString(blob, pw));
            } catch (javax.crypto.AEADBadTagException e) {
                Log.w(TAG, "wrong password saved; waiting for the app to be unlocked again");
                p.edit().remove("pw").remove("pw_sealed").apply();
                return false;
            }

            int seen = p.getInt("seen", -1);
            int max = Calls.maxId(state);
            boolean found = false;
            List<Calls.Call> fresh = Calls.newSince(state, seen);
            SharedPreferences.Editor ed = p.edit().putString("fp", fp).putInt("seen", Math.max(seen, max))
                    .putString("state_now", state.optString("now", ""))
                    .putString("widget", WidgetData.extract(state).toString())
                    .putString("quiet", quietList(state));
            if (state.has("alerts")) {
                // The server sends every alert (new calls, results, failures, drift); show the new ones.
                Alerts.Result r = Alerts.newSince(state, p.getInt("seen_alert", -1));
                if (p.getInt("seen_alert", -1) >= 0) for (Alerts.Alert a : r.fresh) notifyAlert(ctx, a);
                found = r.newCall || (seen >= 0 && !fresh.isEmpty());
                // seq starts at 1, so a baseline of 0 means "show everything from now on" even if the
                // list happened to be empty on the first check.
                ed.putInt("seen_alert", Math.max(Math.max(p.getInt("seen_alert", -1), r.maxSeq), 0));
            } else if (seen >= 0) {
                // Older server: notify new calls directly.
                for (Calls.Call c : fresh) notify(ctx, c);
                found = !fresh.isEmpty();
            }
            // (First check after install only records where we are, so old calls don't notify.)
            if (found) ed.putLong("last_call_ms", System.currentTimeMillis());
            ed.apply();
            return found;
        } catch (Exception e) {
            Log.w(TAG, "check failed: " + e);
            return false;
        }
    }

    /** The encrypted state: the Cloudflare copy first (updated the moment a run finishes; answers 204
     *  "nothing new" when we already have it), GitHub Pages as the fallback. null = nothing new. */
    static String fetchState(String haveIv) throws Exception {
        try {
            String url = STATE_URL + "?have=" + (haveIv == null ? "" : java.net.URLEncoder.encode(haveIv, "UTF-8"));
            return fetch(url);
        } catch (Exception e) {
            Log.w(TAG, "Cloudflare copy unavailable, using GitHub Pages: " + e);
            return fetch(SITE + "state.enc?t=" + System.currentTimeMillis());
        }
    }

    static final String STATE_URL = "https://gold-bias-trigger.davidrussofficialacc.workers.dev/state";

    static String fetch(String url) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setConnectTimeout(20000);
        c.setReadTimeout(20000);
        c.setUseCaches(false);
        try {
            if (c.getResponseCode() == 204) return null;
            if (c.getResponseCode() != 200) throw new Exception("HTTP " + c.getResponseCode());
            try (InputStream in = c.getInputStream()) {
                ByteArrayOutputStream out = new ByteArrayOutputStream();
                byte[] buf = new byte[16384];
                for (int n; (n = in.read(buf)) > 0; ) out.write(buf, 0, n);
                return out.toString(StandardCharsets.UTF_8.name());
            }
        } finally {
            c.disconnect();
        }
    }

    // One Android channel per kind of alert, so any of them can be muted in the phone's notification settings.
    // "calls" keeps its old id, so settings made for it before carry over.
    static final String[][] CHANNELS = {
            {CHANNEL, "Calls and briefs", "Each new call with its brief", "high"},
            {"results", "Results and recaps", "Graded results, the weekly recap and the monthly report", "default"},
            {"warnings", "Problems", "Failed or missing calls, accuracy slipping", "high"},
            {"market", "Market alerts", "Your price alerts, range breaks, data releases, wall touches, level changes, holidays", "high"},
            {"checkpoints", "Checkpoints", "When a scheduled review point is reached", "default"},
    };

    static String channelFor(String kind) {
        switch (kind == null ? "" : kind) {
            case "call": return CHANNEL;
            case "result": case "report": return "results";
            case "problem": case "drift": return "warnings";
            case "checkpoint": return "checkpoints";
            case "break": case "touch": case "release": case "levels": case "holiday": case "price": return "market";
            default: return CHANNEL;
        }
    }

    static void ensureChannel(Context ctx) {
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        for (String[] c : CHANNELS) {
            if (nm.getNotificationChannel(c[0]) != null) continue;
            NotificationChannel ch = new NotificationChannel(c[0], c[1],
                    "high".equals(c[3]) ? NotificationManager.IMPORTANCE_HIGH : NotificationManager.IMPORTANCE_DEFAULT);
            ch.setDescription(c[2]);
            nm.createNotificationChannel(ch);
        }
    }

    static void notifyAlert(Context ctx, Alerts.Alert a) {
        post(ctx, 100000 + a.seq, a.title, a.body, channelFor(a.kind));
    }

    /** The server's list of slots with no call because of an exchange holiday, as "|day|part|day|part|". */
    static String quietList(JSONObject state) {
        org.json.JSONArray a = state.optJSONArray("quiet_slots");
        StringBuilder b = new StringBuilder("|");
        if (a != null) for (int i = 0; i < a.length(); i++) b.append(a.optString(i)).append('|');
        return b.toString();
    }

    static boolean isQuiet(Context ctx, String key) {
        return key != null && !key.isEmpty() && prefs(ctx).getString("quiet", "").contains("|" + key + "|");
    }

    /** The phone's own watchdog: an expected call never showed up (site down, data source down, or offline). */
    static void notifyMissing(Context ctx, String expect) {
        // A call arrived in the last 3 hours (e.g. you ran it yourself just before its slot): not missing.
        if (System.currentTimeMillis() - prefs(ctx).getLong("last_call_ms", 0) < 3 * 3600 * 1000L) return;
        String last = prefs(ctx).getString("state_now", "");
        String since = last.length() >= 16 ? " The app's data was last updated " + last.substring(5, 10) + " "
                + last.substring(11, 16) + " ET." : "";
        post(ctx, 90000 + (int) (System.currentTimeMillis() / 60000 % 9999), "No " + expect + " call yet",
                "It should have arrived by now. GitHub, the data source or your connection may be down." + since,
                "warnings");
    }

    static void post(Context ctx, int id, String title, String body, String channel) {
        ensureChannel(ctx);
        Intent open = new Intent(ctx, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent pi = PendingIntent.getActivity(ctx, id, open, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Notification n = new Notification.Builder(ctx, channel)
                .setSmallIcon(R.drawable.ic_stat)
                .setColor(0xFFE3B341)
                .setContentTitle(title)
                .setContentText(body)
                .setStyle(new Notification.BigTextStyle().bigText(body))
                .setContentIntent(pi)
                .setAutoCancel(true)
                .build();
        try {
            ctx.getSystemService(NotificationManager.class).notify(id, n);
        } catch (SecurityException e) {
            Log.w(TAG, "notifications not allowed");
        }
    }

    static void notify(Context ctx, Calls.Call call) {
        ensureChannel(ctx);
        Intent open = new Intent(ctx, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent pi = PendingIntent.getActivity(ctx, call.id, open,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Notification n = new Notification.Builder(ctx, CHANNEL)
                .setSmallIcon(R.drawable.ic_stat)
                .setColor(0xFFE3B341)
                .setContentTitle(call.title())
                .setContentText(call.body())
                .setContentIntent(pi)
                .setAutoCancel(true)
                .build();
        try {
            ctx.getSystemService(NotificationManager.class).notify(call.id, n);
        } catch (SecurityException e) {
            Log.w(TAG, "notifications not allowed");
        }
    }
}
