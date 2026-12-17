package org.studyinbox.mobile.login

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.util.Log
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.webkit.CookieManager
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import org.studyinbox.mobile.core.local.PlatformCatalog
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.URL
import java.nio.charset.Charset
import java.util.Locale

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
        val hint = "在页面里登录${spec.label}。登录完成后点下方「完成」。"
        val status = TextView(this).apply {
            text = hint
            setPadding(24, 24, 24, 12)
        }
        val web = WebView(this)
        val cookies = CookieManager.getInstance()
        cookies.setAcceptCookie(true)
        cookies.setAcceptThirdPartyCookies(web, true)
        web.settings.javaScriptEnabled = true
        web.settings.domStorageEnabled = true
        web.settings.userAgentString = PlatformCatalog.DESKTOP_UA
        web.settings.useWideViewPort = true
        web.settings.loadWithOverviewMode = true
        web.settings.setSupportZoom(true)
        web.settings.builtInZoomControls = true
        web.settings.displayZoomControls = false
        var hopped = false
        web.webViewClient = object : WebViewClient() {
            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? =
                rewriteYuketangLanding(request)

            override fun onPageFinished(view: WebView, url: String) {
                val header = cookieHeader(spec.cookieUrls)
                if (spec.id == "yiban" && !hopped && PlatformCatalog.cookieHeaderHas(header, spec.cookieNames) && "yooc.me" !in url) {
                    hopped = true
                    view.loadUrl(spec.extraUrls.first())
                    return
                }
                status.text = if (PlatformCatalog.sessionReady(spec.id, url, header)) {
                    "已检测到${spec.label}登录。登录完成后点下方「完成」。"
                } else {
                    hint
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
            setBackgroundColor(0xFFF4F7FC.toInt())
            addView(status)
            addView(web, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f))
            addView(buttons)
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            root.setOnApplyWindowInsetsListener { view, insets ->
                val bars = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
                val ime = insets.getInsets(WindowInsets.Type.ime())
                view.setPadding(bars.left, bars.top, bars.right, maxOf(bars.bottom, ime.bottom))
                WindowInsets.CONSUMED
            }
        }
        setContentView(root)
        // targetSdk 35 在 Android 15 上强制 edge-to-edge。DecorView 要等 setContentView 之后才存在。
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            window.setDecorFitsSystemWindows(false)
            window.insetsController?.setSystemBarsAppearance(
                WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS or WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS,
                WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS or WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS,
            )
        }
        root.requestApplyInsets()
        web.loadUrl(spec.loginUrl)
    }

    /**
     * 雨课堂落地页在第一次排版前就读了锁死的 viewport。加载后再改 meta，WebView 不会把顶栏缩进屏幕。
     * 只拦截 yuketang.cn 的主文档 GET；改写失败就返回 null，让 WebView 自己加载。
     */
    private fun rewriteYuketangLanding(request: WebResourceRequest): WebResourceResponse? {
        if (!request.isForMainFrame || !request.method.equals("GET", ignoreCase = true)) return null
        val uri = request.url ?: return null
        val scheme = uri.scheme?.lowercase() ?: return null
        if (scheme != "https" && scheme != "http") return null
        val host = uri.host?.lowercase() ?: return null
        if (host != "yuketang.cn" && !host.endsWith(".yuketang.cn")) return null
        val url = uri.toString()
        return try {
            val connection = (URL(url).openConnection() as? HttpURLConnection) ?: return null
            try {
                connection.instanceFollowRedirects = false
                connection.connectTimeout = 12_000
                connection.readTimeout = 12_000
                connection.requestMethod = "GET"
                copyLandingHeaders(connection, request)
                connection.connect()
                val code = connection.responseCode
                if (code !in 200..299) {
                    Log.i(TAG, "viewport pass code=$code")
                    return null
                }
                val rawType = connection.contentType.orEmpty()
                if (!rawType.lowercase().contains("html")) {
                    Log.i(TAG, "viewport pass non-html")
                    return null
                }
                val bytes = connection.inputStream.use { readLimited(it, MAX_LANDING_BYTES) }
                if (bytes == null) {
                    Log.i(TAG, "viewport pass large")
                    return null
                }
                val charset = charsetFrom(rawType)
                val rewritten = YuketangLanding.rewrite(bytes.toString(charset), wideViewportContent())
                if (rewritten == null) {
                    Log.i(TAG, "viewport pass unlocked")
                    return null
                }
                Log.i(TAG, "viewport rewritten")
                val mime = rawType.substringBefore(';').trim().ifBlank { "text/html" }
                WebResourceResponse(
                    mime,
                    charset.name(),
                    code,
                    "OK",
                    landingResponseHeaders(connection),
                    ByteArrayInputStream(rewritten.toByteArray(charset)),
                )
            } finally {
                connection.disconnect()
            }
        } catch (error: Exception) {
            Log.i(TAG, "viewport pass error=${error.javaClass.simpleName}")
            null
        }
    }

    /** 让 1200 宽的桌面落地页一开始就缩进当前屏幕，不依赖加载后的脚本。 */
    private fun wideViewportContent(): String {
        val metrics = resources.displayMetrics
        val cssWidth = if (metrics.density > 0f) metrics.widthPixels / metrics.density else 0f
        // 正好铺满时顶栏最右侧还会被裁掉几个字，再留一圈边。
        val scale = (cssWidth / 1200.0 * 0.92).coerceIn(0.2, 1.0)
        val scaleText = String.format(Locale.US, "%.3f", scale)
        return "width=1200, initial-scale=$scaleText, minimum-scale=0.2, maximum-scale=4, user-scalable=yes"
    }

    private fun copyLandingHeaders(connection: HttpURLConnection, request: WebResourceRequest) {
        for ((key, value) in request.requestHeaders) {
            if (key.lowercase() in SKIP_REQUEST_HEADERS) continue
            connection.setRequestProperty(key, value)
        }
        if (connection.getRequestProperty("User-Agent").isNullOrBlank()) {
            connection.setRequestProperty("User-Agent", PlatformCatalog.DESKTOP_UA)
        }
    }

    companion object {
        const val EXTRA_PLATFORM = "platform"
        private const val TAG = "PlatformLogin"
        private const val MAX_LANDING_BYTES = 1_500_000
        private val SKIP_REQUEST_HEADERS = setOf(
            "host",
            "connection",
            "content-length",
            "accept-encoding",
            "transfer-encoding",
            "keep-alive",
            "upgrade",
        )
        private val SKIP_RESPONSE_HEADERS = SKIP_REQUEST_HEADERS + setOf("set-cookie", "content-encoding")
        private val CHARSET_IN_TYPE = Regex("""charset\s*=\s*["']?([^;"'\s]+)""", RegexOption.IGNORE_CASE)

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

        private fun landingResponseHeaders(connection: HttpURLConnection): Map<String, String> {
            val headers = linkedMapOf<String, String>()
            for ((key, values) in connection.headerFields) {
                if (key.isNullOrBlank() || key.lowercase() in SKIP_RESPONSE_HEADERS) continue
                val value = values.lastOrNull()?.takeIf { it.isNotBlank() } ?: continue
                headers[key] = value
            }
            return headers
        }

        private fun charsetFrom(contentType: String): Charset {
            val name = CHARSET_IN_TYPE.find(contentType)?.groupValues?.getOrNull(1)
            return try {
                Charset.forName(name ?: "UTF-8")
            } catch (_: Exception) {
                Charsets.UTF_8
            }
        }

        private fun readLimited(stream: InputStream, max: Int): ByteArray? {
            val out = ByteArrayOutputStream()
            val buffer = ByteArray(8192)
            var total = 0
            while (true) {
                val read = stream.read(buffer)
                if (read < 0) break
                total += read
                if (total > max) return null
                out.write(buffer, 0, read)
            }
            return out.toByteArray()
        }
    }
}
