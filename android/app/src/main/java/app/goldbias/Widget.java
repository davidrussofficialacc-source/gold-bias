package app.goldbias;

import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.util.Log;
import android.widget.RemoteViews;

import java.util.Locale;

import org.json.JSONArray;
import org.json.JSONObject;

/** Home-screen widget: the call that matters right now, its tested accuracy and range, plus the others. */
public class Widget extends AppWidgetProvider {

    @Override
    public void onUpdate(Context ctx, AppWidgetManager m, int[] ids) {
        render(ctx);
        // The system refreshes widgets every 30 minutes: use that to check for new data too.
        PendingResult pr = goAsync();
        new Thread(() -> {
            try {
                Checker.check(ctx);
            } finally {
                render(ctx);
                pr.finish();
            }
        }).start();
    }

    /** Redraw every placed widget from the last saved state (no network). */
    static void render(Context ctx) {
        try {
            AppWidgetManager m = AppWidgetManager.getInstance(ctx);
            if (m == null) return;
            int[] ids = m.getAppWidgetIds(new ComponentName(ctx, Widget.class));
            if (ids == null || ids.length == 0) return;
            m.updateAppWidget(ids, views(ctx));
        } catch (Exception e) {
            Log.w(Checker.TAG, "widget render failed: " + e);
        }
    }

    static RemoteViews views(Context ctx) {
        RemoteViews v = new RemoteViews(ctx.getPackageName(), R.layout.widget);
        Intent open = new Intent(ctx, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        v.setOnClickPendingIntent(R.id.w_root, PendingIntent.getActivity(ctx, 7, open,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE));

        String saved = Checker.prefs(ctx).getString("widget", null);
        JSONArray calls = null;
        String dataNow = "";
        try {
            if (saved != null) {
                JSONObject o = new JSONObject(saved);
                calls = o.optJSONArray("calls");
                dataNow = o.optString("now", "");
            }
        } catch (Exception ignored) {
        }
        int i = calls == null ? -1 : WidgetData.focus(calls, System.currentTimeMillis());
        if (i < 0) {
            v.setTextViewText(R.id.w_kind, "GOLD BIAS");
            v.setTextViewText(R.id.w_status, "");
            v.setTextViewText(R.id.w_lean, "—");
            v.setTextColor(R.id.w_lean, 0xFFA2A6AE);
            v.setTextViewText(R.id.w_detail, "Open the app once and unlock it");
            v.setTextViewText(R.id.w_range, "");
            v.setTextViewText(R.id.w_others, "");
            v.setTextViewText(R.id.w_updated, "");
            return v;
        }
        JSONObject c = calls.optJSONObject(i);
        String lean = c.optString("lean", "neutral");
        v.setTextViewText(R.id.w_kind, WidgetData.name(c.optString("kind")));
        v.setTextViewText(R.id.w_status, WidgetData.status(c, System.currentTimeMillis()));
        v.setTextViewText(R.id.w_lean, lean.toUpperCase(Locale.US));
        v.setTextColor(R.id.w_lean, WidgetData.color(lean));
        v.setTextViewText(R.id.w_detail, WidgetData.detail(c));
        v.setTextViewText(R.id.w_range, WidgetData.range(c));
        v.setTextViewText(R.id.w_others, WidgetData.others(calls, i));
        String t = WidgetData.hhmm(dataNow);
        v.setTextViewText(R.id.w_updated, t.isEmpty() ? "" : "data " + t + " ET");
        return v;
    }
}
