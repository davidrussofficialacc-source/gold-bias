package app.goldbias;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.SystemClock;
import android.webkit.JavascriptInterface;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

/** The app is the gold-bias site, full screen, plus background notifications for new calls. */
public class MainActivity extends Activity {
    private WebView web;
    private long pausedAt = 0;

    // Shares the unlocked password with the background checker (kept in app-private storage on the phone).
    private static final String HOOK =
        "(function(){if(!window.GoldBiasApp)return;" +
        "var s=function(){var p=localStorage.getItem('gb_pw');if(p)GoldBiasApp.setPw(p);};s();" +
        "var f=document.getElementById('lockform');" +
        "if(f&&!f.__gb){f.__gb=1;f.addEventListener('submit',function(){setTimeout(s,100);});}})();";

    private static final String OFFLINE =
        "<html><body style='background:#0d0e10;color:#ddd;font-family:sans-serif;display:grid;place-items:center;height:90vh;text-align:center'>" +
        "<div><h2 style='color:#e3b341'>Gold Bias</h2><p>No connection.</p>" +
        "<button style='padding:12px 24px;font-size:16px;border-radius:8px;border:0;background:#e3b341' " +
        "onclick=\"location.href='" + Checker.SITE + "'\">Try again</button></div></body></html>";

    @SuppressLint({"SetJavaScriptEnabled", "AddJavascriptInterface"})
    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        web = new WebView(this);
        web.setBackgroundColor(0xFF0D0E10);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setCacheMode(WebSettings.LOAD_DEFAULT);
        s.setMediaPlaybackRequiresUserGesture(true);
        // Nothing local is ever loaded: no file or content:// access for the page (the default for this
        // target SDK, set explicitly so it can't change silently).
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);

        web.addJavascriptInterface(new Bridge(), "GoldBiasApp");
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                Uri u = r.getUrl();
                if (u.toString().startsWith(Checker.SITE)) return false;
                // Anything outside the app (e.g. GitHub, news links) opens in the normal browser.
                try { startActivity(new Intent(Intent.ACTION_VIEW, u)); } catch (ActivityNotFoundException ignored) {}
                return true;
            }

            @Override
            public void onPageFinished(WebView v, String url) {
                if (url != null && url.startsWith(Checker.SITE)) v.evaluateJavascript(HOOK, null);
            }

            @Override
            public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
                if (r.isForMainFrame()) v.loadDataWithBaseURL(Checker.SITE, OFFLINE, "text/html", "utf-8", null);
            }
        });
        setContentView(web);

        if (saved != null) web.restoreState(saved);
        else web.loadUrl(Checker.SITE);

        // The emulator test launches with this flag to check the Keystore round trip (seal + unseal a dummy value).
        if (getIntent() != null && getIntent().getBooleanExtra("gb_selftest", false)) {
            new Thread(() -> android.util.Log.i(Checker.TAG, "keystore selftest: " + Checker.keystoreSelfTest())).start();
        }
        Checker.ensureChannel(this);
        if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 1);
        }
        Schedule.all(getApplicationContext());
    }

    private class Bridge {
        /** Export: hand the spreadsheet text to Android's share sheet (save to Drive, email, etc.). */
        @JavascriptInterface
        public void shareText(String name, String text) {
            if (text == null || text.length() > 5_000_000) return;
            Intent send = new Intent(Intent.ACTION_SEND).setType("text/csv")
                    .putExtra(Intent.EXTRA_SUBJECT, name == null ? "gold-bias.csv" : name)
                    .putExtra(Intent.EXTRA_TITLE, name == null ? "gold-bias.csv" : name)
                    .putExtra(Intent.EXTRA_TEXT, text);
            runOnUiThread(() -> {
                try { startActivity(Intent.createChooser(send, "Export Gold Bias data")); }
                catch (ActivityNotFoundException ignored) {}
            });
        }

        @JavascriptInterface
        public void setPw(String pw) {
            Checker.savePassword(getApplicationContext(), pw);
            // First check records the current calls, so only later ones notify.
            new Thread(() -> Checker.check(getApplicationContext())).start();
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        // Back after a while: refresh the numbers without reloading the page.
        if (pausedAt > 0 && SystemClock.elapsedRealtime() - pausedAt > 5 * 60 * 1000L) {
            web.evaluateJavascript("typeof load==='function'&&load()", null);
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        pausedAt = SystemClock.elapsedRealtime();
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        web.saveState(out);
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        if (web.canGoBack()) web.goBack();
        else super.onBackPressed();
    }
}
