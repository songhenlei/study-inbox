package org.studyinbox.mobile;

import android.app.Application;
import android.webkit.WebView;

public final class InboxApp extends Application {
    @Override public void onCreate() {
        super.onCreate();
        // Before any WebView or CookieManager is created in the login process.
        if (getProcessName().endsWith(":yooc")) {
            WebView.setDataDirectorySuffix("yooc");
        }
        WebView.setWebContentsDebuggingEnabled(false);
    }
}
