package org.studyinbox.mobile.login

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.webkit.CookieManager
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import org.studyinbox.mobile.core.local.PlatformCatalog

/** 各平台自己的 WebView 登录。Cookie 留在本应用的 CookieManager，不读其他应用。 */
class PlatformLoginActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val platform = intent.getStringExtra(EXTRA_PLATFORM)
        val spec = platform?.let { PlatformCatalog.get(it) }
        if (spec == null) {
            finish()
            return
        }
        val status = TextView(this).apply {
            text = "在页面里登录${spec.label}。完成后点右下角。"
            setPadding(24, 24, 24, 12)
        }
        val web = WebView(this)
        val cookies = CookieManager.getInstance()
        cookies.setAcceptCookie(true)
        cookies.setAcceptThirdPartyCookies(web, true)
        web.settings.javaScriptEnabled = true
        web.settings.domStorageEnabled = true
        web.settings.userAgentString = PlatformCatalog.DESKTOP_UA
        var hopped = false
        web.webViewClient = object : WebViewClient() {
            override fun onPageFinished(view: WebView, url: String) {
                val header = cookieHeader(spec.cookieUrls)
                if (spec.id == "yiban" && !hopped && PlatformCatalog.cookieHeaderHas(header, spec.cookieNames) && "yooc.me" !in url) {
                    hopped = true
                    view.loadUrl(spec.extraUrls.first())
                    return
                }
                status.text = if (PlatformCatalog.sessionReady(spec.id, url, header)) {
                    "已检测到${spec.label}登录"
                } else {
                    "请在页面里完成${spec.label}登录"
                }
            }
        }
        val done = Button(this).apply {
            text = "完成"
            setOnClickListener {
                val header = cookieHeader(spec.cookieUrls)
                val ready = PlatformCatalog.sessionReady(spec.id, web.url.orEmpty(), header)
                if (!ready) {
                    Toast.makeText(this@PlatformLoginActivity, "还没有检测到登录成功", Toast.LENGTH_SHORT).show()
                    return@setOnClickListener
                }
                cookies.flush()
                setResult(RESULT_OK, Intent().putExtra(EXTRA_PLATFORM, spec.id))
                finish()
            }
        }
        val clear = Button(this).apply {
            text = "清除并重开"
            setOnClickListener {
                clearCookies(spec.cookieUrls, spec.cookieNames)
                hopped = false
                web.loadUrl(spec.loginUrl)
            }
        }
        val cancel = Button(this).apply {
            text = "取消"
            setOnClickListener { finish() }
        }
        val buttons = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            addView(done, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
            addView(clear, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
            addView(cancel, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        }
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            addView(status)
            addView(web, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f))
            addView(buttons)
        }
        setContentView(root)
        web.loadUrl(spec.loginUrl)
    }

    companion object {
        const val EXTRA_PLATFORM = "platform"

        fun intent(context: Context, platform: String): Intent =
            Intent(context, PlatformLoginActivity::class.java).putExtra(EXTRA_PLATFORM, platform)

        fun cookieHeader(urls: List<String>): String =
            urls.mapNotNull { CookieManager.getInstance().getCookie(it) }.joinToString("; ")

        fun clearCookies(urls: List<String>, names: Set<String>) {
            val manager = CookieManager.getInstance()
            for (url in urls) {
                for (name in names) {
                    for (line in PlatformCatalog.expireCookieHeaders(url, name)) {
                        manager.setCookie(url, line)
                    }
                }
            }
            manager.flush()
        }
    }
}
