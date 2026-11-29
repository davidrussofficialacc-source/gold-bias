#!/usr/bin/env bash
# Emulator smoke test: install, launch, run the background check and the alarm path, look for crashes.
set -u
APK="$1"
PKG=app.goldbias
mkdir -p smoke
fail=0

adb install -r "$APK"
adb shell pm grant $PKG android.permission.POST_NOTIFICATIONS || true
adb logcat -c
adb shell am start -W -n $PKG/.MainActivity --ez gb_selftest true
sleep 30
adb shell screencap -p /sdcard/launch.png && adb pull /sdcard/launch.png smoke/launch.png

adb shell pidof $PKG > /dev/null || { echo "FAIL: app is not running after launch"; fail=1; }

# Background job and alarm are scheduled
adb shell dumpsys jobscheduler $PKG | grep -q "CheckJob" && echo "ok: periodic job scheduled" || { echo "FAIL: no job"; fail=1; }
adb shell dumpsys alarm | grep -q "$PKG" && echo "ok: call-time alarm set" || { echo "FAIL: no alarm"; fail=1; }

# Run the background check now
adb shell cmd jobscheduler run -f $PKG 1 && echo "ok: background check ran" || { echo "FAIL: job did not run"; fail=1; }
sleep 10

# Home-screen widget is registered (only the system may send it refreshes; the background check above
# already ran its redraw path)
adb shell dumpsys appwidget | grep -q "goldbias.Widget" && echo "ok: widget registered" || { echo "FAIL: widget not registered"; fail=1; }

# Reboot path: re-schedules without crashing
adb shell am broadcast -a android.intent.action.MY_PACKAGE_REPLACED -p $PKG > /dev/null 2>&1 || true
sleep 5

adb logcat -d > smoke/logcat.txt
# Saved password is sealed with the Android Keystore: the round trip must work on a real Android image
grep -q "keystore selftest: ok" smoke/logcat.txt && echo "ok: keystore seal/unseal" || { echo "FAIL: keystore"; grep "keystore selftest" smoke/logcat.txt; fail=1; }
if grep -q "FATAL EXCEPTION" smoke/logcat.txt; then
  echo "FAIL: crash"; grep -A 25 "FATAL EXCEPTION" smoke/logcat.txt | head -60; fail=1
else
  echo "ok: no crashes"
fi
grep -E "GoldBias" smoke/logcat.txt | tail -20 || true
exit $fail
