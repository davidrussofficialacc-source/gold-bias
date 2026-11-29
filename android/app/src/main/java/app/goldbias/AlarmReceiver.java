package app.goldbias;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Fires just after a scheduled call time; checks, and retries a few times if the call isn't out yet. */
public class AlarmReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        final Context ctx = context.getApplicationContext();
        final int attempt = intent.getIntExtra("attempt", 0);
        final String expect = intent.getStringExtra("expect");
        final String day = intent.getStringExtra("day");
        final PendingResult done = goAsync();
        new Thread(() -> {
            try {
                boolean found = Checker.check(ctx);
                // An exchange holiday means no call for this slot: nothing to wait for or warn about.
                boolean quiet = Checker.isQuiet(ctx, Schedule.quietKey(day, expect));
                if (!found && !quiet && attempt < Schedule.MAX_RETRIES) Schedule.retry(ctx, attempt + 1, expect, day);
                else {
                    // Retried for ~15 minutes and the call this slot expects never showed up: say so.
                    if (!found && !quiet && expect != null && !expect.isEmpty()) Checker.notifyMissing(ctx, expect);
                    Schedule.nextAlarm(ctx);
                }
            } catch (RuntimeException e) {
                android.util.Log.w(Checker.TAG, "alarm check failed: " + e);
            } finally {
                done.finish();
            }
        }).start();
    }
}
