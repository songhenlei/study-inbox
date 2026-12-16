package org.studyinbox.mobile;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.Insets;
import android.os.Build;
import android.os.Bundle;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.webkit.ConsoleMessage;
import android.webkit.CookieManager;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;
import android.net.Uri;

import java.io.ByteArrayInputStream;
import java.net.URI;

abstract class BrowserActivity extends Activity {
    static final int BLUE = 0xff0865ca, INK = 0xff122945, MUTED = 0xff526782;
    WebView web;
    private TextView subtitle;
    private ProgressBar progress;
    private LinearLayout error;
    private Button retry;
    private boolean failed;

    abstract String title();
    abstract String startPage();
    abstract String errorHint();
    abstract void actions(LinearLayout bar);
    abstract boolean allowed(URI url);
    boolean resourceAllowed(URI url) { return allowed(url); }
    void externalLink(URI url) { toast("已阻止跳转，请在当前站点完成操作"); }
    void pageChanged(URI url, boolean ready) {}
    boolean pickFile(ValueCallback<Uri[]> callback) { return false; }

    @SuppressLint("SetJavaScriptEnabled")
    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.WHITE);
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
            root.setOnApplyWindowInsetsListener((view, insets) -> {
                Insets pad = insets.getInsets(WindowInsets.Type.systemBars()
                        | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                view.setPadding(pad.left, pad.top, pad.right, pad.bottom);
                return WindowInsets.CONSUMED;
            });
        }

        LinearLayout bar = new LinearLayout(this);
        bar.setPadding(dp(14), dp(6), dp(6), dp(6));
        bar.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout brand = new LinearLayout(this);
        brand.setOrientation(LinearLayout.VERTICAL);
        brand.addView(label(title(), 17, INK, true));
        subtitle = label("", 12, MUTED, false);
        subtitle.setSingleLine();
        subtitle.setEllipsize(TextUtils.TruncateAt.END);
        brand.addView(subtitle);
        bar.addView(brand, new LinearLayout.LayoutParams(0, -2, 1));
        actions(bar);
        root.addView(bar, -1, -2);
        progress = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        root.addView(progress, -1, dp(2));

        FrameLayout content = new FrameLayout(this);
        root.addView(content, new LinearLayout.LayoutParams(-1, 0, 1));
        web = new WebView(this);
        content.addView(web, -1, -1);
        error = new LinearLayout(this);
        error.setOrientation(LinearLayout.VERTICAL);
        error.setGravity(Gravity.CENTER);
        error.setPadding(dp(28), 0, dp(28), 0);
        error.setBackgroundColor(0xfff4f7fc);
        TextView heading = label("暂时无法连接", 22, INK, true);
        heading.setCompoundDrawablesWithIntrinsicBounds(0, R.drawable.inbox, 0, 0);
        heading.setCompoundDrawablePadding(dp(18));
        error.addView(heading);
        TextView help = label(errorHint(), 15, MUTED, false);
        help.setGravity(Gravity.CENTER);
        help.setLineSpacing(0, 1.4f);
        help.setPadding(0, dp(12), 0, dp(14));
        error.addView(help);
        retry = action(error, "重新连接", v -> open(startPage()));
        error.setVisibility(View.GONE);
        content.addView(error, -1, -1);
        setContentView(root);

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        s.setSupportMultipleWindows(false);
        s.setJavaScriptCanOpenWindowsAutomatically(false);
        s.setUseWideViewPort(true);
        s.setLoadWithOverviewMode(true);
        s.setBuiltInZoomControls(true);
        s.setDisplayZoomControls(false);
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, false);
        web.setWebViewClient(new Client());
        web.setWebChromeClient(new WebChromeClient() {
            @Override public void onProgressChanged(WebView view, int value) {
                progress.setProgress(value);
                progress.setVisibility(value == 100 || failed ? View.INVISIBLE : View.VISIBLE);
            }

            @Override public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> result,
                    FileChooserParams params) {
                return allowed(Sites.parse(view.getUrl())) && pickFile(result);
            }

            @Override public boolean onConsoleMessage(ConsoleMessage message) {
                return true;
            }
        });
        if (Build.VERSION.SDK_INT >= 33) {
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(0, this::back);
        }
        open(startPage());
    }

    final void open(String url) {
        URI u = Sites.parse(url);
        if (allowed(u)) {
            subtitle.setText(u.getRawAuthority());
            web.loadUrl(url);
        }
    }

    final void refresh() {
        if (failed || !allowed(Sites.parse(web.getUrl()))) open(startPage());
        else web.reload();
    }

    private void showError() {
        failed = true;
        pageChanged(null, false);
        progress.setVisibility(View.INVISIBLE);
        web.setVisibility(View.INVISIBLE);
        error.setVisibility(View.VISIBLE);
        retry.requestFocus();
    }

    private final class Client extends WebViewClient {
        @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            URI url = Sites.parse(request.getUrl().toString());
            if (!request.isForMainFrame()) return !resourceAllowed(url);
            if (allowed(url)) return false;
            if (request.hasGesture()) externalLink(url);
            return true;
        }

        @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
            URI url = Sites.parse(request.getUrl().toString());
            if (request.isForMainFrame() ? allowed(url) : resourceAllowed(url)) return null;
            return new WebResourceResponse("text/plain", "utf-8", 403, "Blocked", null,
                    new ByteArrayInputStream(new byte[0]));
        }

        @Override public void onPageStarted(WebView view, String raw, Bitmap icon) {
            URI url = Sites.parse(raw);
            if (!allowed(url)) {
                view.stopLoading();
                showError();
                return;
            }
            failed = false;
            web.setVisibility(View.VISIBLE);
            error.setVisibility(View.GONE);
            subtitle.setText(url.getRawAuthority());
            pageChanged(url, false);
        }

        @Override public void onPageFinished(WebView view, String url) {
            if (!failed && url != null && url.equals(view.getUrl())) pageChanged(Sites.parse(url), true);
        }

        @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
            if (request.isForMainFrame()) showError();
        }

        @Override public void onReceivedHttpError(WebView view, WebResourceRequest request,
                WebResourceResponse response) {
            if (request.isForMainFrame() && response.getStatusCode() >= 500) showError();
        }
    }

    final Button action(LinearLayout parent, String name, View.OnClickListener click) {
        Button b = new Button(this, null, android.R.attr.borderlessButtonStyle);
        b.setTextColor(BLUE);
        b.setTextSize(15);
        b.setText(name);
        b.setPadding(dp(9), 0, dp(9), 0);
        b.setMinWidth(dp(48));
        b.setMinimumWidth(dp(48));
        b.setMinHeight(dp(48));
        b.setOnClickListener(click);
        parent.addView(b, -2, -2);
        return b;
    }

    final TextView label(String text, int size, int color, boolean bold) {
        TextView v = new TextView(this);
        v.setText(text);
        v.setTextColor(color);
        v.setTextSize(size);
        if (bold) v.setTypeface(android.graphics.Typeface.DEFAULT_BOLD);
        return v;
    }

    final int dp(int n) { return Math.round(n * getResources().getDisplayMetrics().density); }
    final void toast(String text) { Toast.makeText(this, text, Toast.LENGTH_LONG).show(); }

    private void back() {
        if (web.canGoBack()) web.goBack();
        else finish();
    }

    @Override public void onBackPressed() { back(); }

    @Override protected void onPause() {
        web.onPause();
        super.onPause();
    }

    @Override protected void onResume() {
        super.onResume();
        web.onResume();
    }

    @Override protected void onDestroy() {
        web.stopLoading();
        web.setWebChromeClient(null);
        web.setWebViewClient(new WebViewClient());
        ((FrameLayout) web.getParent()).removeView(web);
        web.destroy();
        super.onDestroy();
    }
}
