package org.studyinbox.mobile.ui

import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import kotlinx.serialization.json.JsonPrimitive
import okhttp3.OkHttpClient
import okhttp3.Request
import org.studyinbox.mobile.core.AddressResult
import org.studyinbox.mobile.core.ServerAddress
import org.studyinbox.mobile.core.pcTokenHeaders
import java.io.FilterInputStream
import java.util.concurrent.TimeUnit

@SuppressLint("SetJavaScriptEnabled")
@Composable
fun PcWebScreen(address: String, token: String, export: () -> Unit) {
    val context = LocalContext.current
    val origin = (ServerAddress.normalize(address) as? AddressResult.Ok)?.origin
    if (origin == null) {
        Text("请先在设置里填写电脑地址", Modifier.padding(16.dp))
        return
    }
    val url = "$origin/web/"
    val exportCurrent by rememberUpdatedState(export)
    var page by remember(url, token) { mutableStateOf<WebView?>(null) }
    var failed by remember(url, token) { mutableStateOf(false) }
    var loading by remember(url, token) { mutableStateOf(true) }
    var chooser by remember { mutableStateOf<ValueCallback<Array<Uri>>?>(null) }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        chooser?.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(result.resultCode, result.data))
        chooser = null
    }
    DisposableEffect(Unit) {
        onDispose { chooser?.onReceiveValue(null) }
    }
    Box(Modifier.fillMaxSize()) {
        key(url, token) {
            AndroidView(
                modifier = Modifier.fillMaxSize(),
                factory = { viewContext ->
                    WebView(viewContext).apply {
                        page = this
                        settings.javaScriptEnabled = true
                        settings.domStorageEnabled = true
                        settings.allowFileAccess = false
                        settings.allowContentAccess = false
                        // Do not open separate, untracked WebViews for links.
                        settings.setSupportMultipleWindows(false)
                        webChromeClient = object : WebChromeClient() {
                            override fun onShowFileChooser(
                                webView: WebView, callback: ValueCallback<Array<Uri>>, params: FileChooserParams,
                            ): Boolean {
                                chooser?.onReceiveValue(null)
                                chooser = callback
                                try {
                                    picker.launch(params.createIntent())
                                } catch (_: ActivityNotFoundException) {
                                    chooser = null
                                    callback.onReceiveValue(null)
                                }
                                return true
                            }
                        }
                        webViewClient = object : WebViewClient() {
                            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                                val target = request.url
                                if (target.toString() == WEB_EXPORT && request.isForMainFrame) {
                                    exportCurrent()
                                    return true
                                }
                                if (target.sameOrigin(origin)) return false
                                if (request.isForMainFrame && request.hasGesture() && target.scheme in setOf("http", "https")) {
                                    runCatching { context.startActivity(Intent(Intent.ACTION_VIEW, target)) }
                                }
                                return true
                            }

                            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
                                if (request.method != "GET" || !request.url.sameOrigin(origin)) return null
                                if (request.url.path == "/api/events" && token.isNotBlank()) {
                                    return pcEvents(request, token)
                                }
                                if (!request.isForMainFrame) return null
                                if (request.url.path !in setOf("/web", "/web/", "/web/index.html")) return null
                                val target = if (request.url.path == "/web") url else request.url.toString()
                                return pcDocument(target, origin, token)
                            }

                            override fun onPageFinished(view: WebView, url: String) {
                                loading = false
                            }

                            override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
                                if (request.isForMainFrame) {
                                    failed = true
                                    loading = false
                                }
                            }

                            override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, response: WebResourceResponse) {
                                if (request.isForMainFrame) {
                                    failed = true
                                    loading = false
                                }
                            }
                        }
                        setDownloadListener { downloadUrl, _, _, mime, _ ->
                            if (downloadUrl.startsWith("blob:$origin/") && mime in setOf("text/calendar", "application/octet-stream") ||
                                downloadUrl == "$origin/api/export/schedule.ics") exportCurrent()
                        }
                        loadUrl(url)
                    }
                },
                onRelease = {
                    it.stopLoading()
                    it.destroy()
                },
                update = {},
            )
        }
        if (loading) LinearProgressIndicator(Modifier.fillMaxWidth())
        if (failed) {
            Surface(Modifier.fillMaxSize()) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("无法打开电脑版界面，请检查电脑地址和网络。")
                    Button(onClick = {
                        failed = false
                        loading = true
                        page?.loadUrl(url)
                    }) { Text("重试") }
                }
            }
        }
    }
}

private const val WEB_EXPORT = "study-inbox-export://schedule"
private val documentClient = OkHttpClient.Builder().followRedirects(false).followSslRedirects(false)
    .callTimeout(12, TimeUnit.SECONDS).build()

private val eventsClient = documentClient.newBuilder().callTimeout(0, TimeUnit.SECONDS)
    .readTimeout(0, TimeUnit.SECONDS).build()

private fun pcEvents(request: WebResourceRequest, token: String): WebResourceResponse {
    try {
        val builder = Request.Builder().url(request.url.toString()).header("Accept", "text/event-stream")
        pcTokenHeaders(token).forEach { (key, value) -> builder.header(key, value) }
        request.requestHeaders.entries.firstOrNull { it.key.equals("Last-Event-ID", ignoreCase = true) }?.let {
            builder.header(it.key, it.value)
        }
        val response = eventsClient.newCall(builder.build()).execute()
        val body = response.body
        if (response.isSuccessful && body?.contentType()?.subtype == "event-stream") {
            val stream = object : FilterInputStream(body.byteStream()) {
                override fun close() = response.close()
            }
            return WebResourceResponse("text/event-stream", "UTF-8", 200, "OK",
                mapOf("Cache-Control" to "no-store"), stream)
        }
        response.close()
    } catch (_: Exception) {
        // EventSource owns the reconnect loop.
    }
    return badGateway()
}

private fun Uri.sameOrigin(origin: String): Boolean {
    val expected = Uri.parse(origin)
    fun Uri.effectivePort() = if (port != -1) port else if (scheme == "https") 443 else 80
    return scheme == expected.scheme && host.equals(expected.host, ignoreCase = true) &&
        effectivePort() == expected.effectivePort() && userInfo == null
}

private fun pcDocument(url: String, origin: String, token: String): WebResourceResponse {
    try {
        val request = Request.Builder().url(url)
        val headers = pcTokenHeaders(token)
        headers.forEach { (name, value) -> request.header(name, value) }
        documentClient.newCall(request.build()).execute().use { response ->
            val body = response.body
            if (response.isSuccessful && body != null && body.contentType()?.subtype == "html") {
                val html = body.string()
                val head = Regex("<head(?:\\s[^>]*)?>", RegexOption.IGNORE_CASE).find(html)
                if (head != null) {
                    val script = pcScript(origin, headers)
                    val index = head.range.last + 1
                    val document = html.substring(0, index) + script + html.substring(index)
                    return WebResourceResponse("text/html", "UTF-8", 200, "OK",
                        mapOf("Cache-Control" to "no-store"), document.byteInputStream())
                }
            }
        }
    } catch (_: Exception) {
        // The WebView presents a retry action for a failed main frame.
    }
    return badGateway()
}

private fun badGateway() = WebResourceResponse("text/plain", "UTF-8", 502, "Bad Gateway",
    mapOf("Cache-Control" to "no-store"), "".byteInputStream())

/** The desktop web bundle uses fetch for writes. Keep credentials scoped to the configured PC API. */
private fun pcScript(origin: String, headers: Map<String, String>): String {
    fun literal(value: String) = JsonPrimitive(value).toString().replace("<", "\\u003c")
    val authorization = headers.entries.joinToString("\n") { (key, value) ->
        "headers.set(${literal(key)}, ${literal(value)});"
    }
    return """
        <script>
        (() => {
          document.currentScript.remove();
          const pcOrigin = new URL(${literal(origin)}).origin;
          const fetchRequest = window.fetch.bind(window);
          window.fetch = (input, options) => {
            const request = new Request(input, options);
            const url = new URL(request.url);
            if (url.origin !== pcOrigin || !url.pathname.startsWith('/api/')) return fetchRequest(input, options);
            const headers = new Headers(request.headers);
            $authorization
            return fetchRequest(new Request(request, { headers, redirect: 'error' }));
          };
          document.addEventListener('click', event => {
            const link = event.target.closest?.('a[download]');
            if (link?.download === 'study-inbox-schedule.ics' && link.href.startsWith('blob:')) {
              event.preventDefault();
              location.href = '$WEB_EXPORT';
            }
          }, true);
        })();
        </script>
    """.trimIndent()
}
