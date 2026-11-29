package app.goldbias;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.app.job.JobInfo;
import android.app.job.JobScheduler;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.util.Log;

import java.time.DayOfWeek;
import java.time.LocalTime;
import java.time.ZoneId;
import java.time.ZonedDateTime;

/**
 * Two ways the app checks for new calls:
 *  - an exact alarm a few minutes after each scheduled call (07:45, 10:00 and 17:30 New York time),
 *    retried every 3 minutes until the call shows up, so the notification arrives on time;
 *  - a background job about every 15 minutes, which also catches runs started from the Run buttons.
 */
public final class Schedule {
    private Schedule() {}

    static final ZoneId NY = ZoneId.of("America/New_York");
    static final LocalTime[] SLOTS = {LocalTime.of(7, 48), LocalTime.of(10, 3), LocalTime.of(17, 33)};
    static final int MAX_RETRIES = 5;
    static final long RETRY_MS = 3 * 60 * 1000L;
    static final int PERIODIC_JOB = 1;

    /** Never lets a scheduling problem crash the app; each part is set up independently. */
    static void all(Context ctx) {
        try { periodic(ctx); } catch (RuntimeException e) { Log.w(Checker.TAG, "periodic check not scheduled: " + e); }
        try { nextAlarm(ctx); } catch (RuntimeException e) { Log.w(Checker.TAG, "call-time alarm not set: " + e); }
    }

    static void periodic(Context ctx) {
        JobScheduler js = ctx.getSystemService(JobScheduler.class);
        if (js.getPendingJob(PERIODIC_JOB) != null) return;
        js.schedule(new JobInfo.Builder(PERIODIC_JOB, new ComponentName(ctx, CheckJob.class))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setPeriodic(15 * 60 * 1000L)
                .setPersisted(true)
                .build());
    }

    /** Next slot after now, skipping Saturdays (no calls). */
    static ZonedDateTime nextSlot(ZonedDateTime now) {
        ZonedDateTime day = now.withZoneSameInstant(NY);
        for (int d = 0; d < 8; d++) {
            ZonedDateTime date = day.plusDays(d);
            if (date.getDayOfWeek() == DayOfWeek.SATURDAY) continue;
            for (LocalTime t : SLOTS) {
                ZonedDateTime at = date.toLocalDate().atTime(t).atZone(NY);
                if (at.isAfter(now)) return at;
            }
        }
        return now.plusHours(6);
    }

    static void nextAlarm(Context ctx) {
        set(ctx, nextSlot(ZonedDateTime.now(NY)).toInstant().toEpochMilli(), 0);
    }

    static void retry(Context ctx, int attempt) {
        set(ctx, System.currentTimeMillis() + RETRY_MS, attempt);
    }

    private static void set(Context ctx, long at, int attempt) {
        AlarmManager am = ctx.getSystemService(AlarmManager.class);
        Intent i = new Intent(ctx, AlarmReceiver.class).putExtra("attempt", attempt);
        PendingIntent pi = PendingIntent.getBroadcast(ctx, 0, i,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        boolean exact = Build.VERSION.SDK_INT < 31 || am.canScheduleExactAlarms();
        if (exact) am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi);
        else am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi);
    }
}
