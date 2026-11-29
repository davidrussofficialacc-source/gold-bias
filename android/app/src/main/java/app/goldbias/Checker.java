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

    static void savePassword(Context c, String pw) {
        if (pw == null || pw.isEmpty()) return;
        SharedPreferences p = prefs(c);
        if (pw.equals(p.getString("pw", null))) return;
        // New password: forget the cached state so the next check decrypts fresh.
        p.edit().putString("pw", pw).remove("fp").apply();
    }

    /** Returns true when at least one new call was found (and notified). */
    static synchronized boolean check(Context ctx) {
        SharedPreferences p = prefs(ctx);
        String pw = p.getString("pw", null);
        if (pw == null) return false;
        try {
            String blob = fetch(SITE + "state.enc?t=" + System.currentTimeMillis());
            String fp = Vault.fingerprint(blob);
            if (fp.equals(p.getString("fp", null))) return false;   // nothing published since last time

            JSONObject state;
            try {
                state = new JSONObject(Vault.decryptString(blob, pw));
            } catch (javax.crypto.AEADBadTagException e) {
                Log.w(TAG, "wrong password saved; waiting for the app to be unlocked again");
                p.edit().remove("pw").apply();
                return false;
            }

            int seen = p.getInt("seen", -1);
            int max = Calls.maxId(state);
            boolean found = false;
            if (seen < 0) {
                // First check after install: remember where we are, don't notify old calls.
            } else {
                List<Calls.Call> fresh = Calls.newSince(state, seen);
                for (Calls.Call c : fresh) notify(ctx, c);
                found = !fresh.isEmpty();
            }
            p.edit().putString("fp", fp).putInt("seen", Math.max(seen, max)).apply();
            return found;
        } catch (Exception e) {
            Log.w(TAG, "check failed: " + e);
            return false;
        }
    }

    static String fetch(String url) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setConnectTimeout(20000);
        c.setReadTimeout(20000);
        c.setUseCaches(false);
        try {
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

    static void ensureChannel(Context ctx) {
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        if (nm.getNotificationChannel(CHANNEL) != null) return;
        NotificationChannel ch = new NotificationChannel(CHANNEL, "Gold calls", NotificationManager.IMPORTANCE_HIGH);
        ch.setDescription("A new New York, overnight or Sunday gap call");
        nm.createNotificationChannel(ch);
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
