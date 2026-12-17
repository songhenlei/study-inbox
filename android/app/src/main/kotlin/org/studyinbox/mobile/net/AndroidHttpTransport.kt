package org.studyinbox.mobile.net

import okhttp3.ConnectionPool
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.studyinbox.mobile.core.HttpRequest
import org.studyinbox.mobile.core.HttpResponse
import org.studyinbox.mobile.core.HttpTransport
import org.studyinbox.mobile.core.TransportException
import org.studyinbox.mobile.core.TransportKind
import java.io.IOException
import java.io.InterruptedIOException
import java.net.ConnectException
import java.net.SocketTimeoutException
import java.net.UnknownHostException
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLException

/**
 * 不附加 Origin。局域网写入依赖服务端对「没有 Origin」的本机/LAN 客户端放行。
 *
 * 电脑 Uvicorn 默认 5 秒关掉空闲
 * keep-alive；抓取超过这个时间后再复用旧连接，写入会直接失败。OkHttp 4.12 对这种
 * HTTP/1.1 connection reset 不会在同一条路由上自动重放，所以这里再发一次。
 * 设备同步的 upsert、忽略、删除和状态补丁在电脑上是幂等的，重放不会多出任务。
 * 非幂等写请求可以禁用重放。超时、DNS 和 TLS 失败不重试。
 */
class AndroidHttpTransport : HttpTransport {
    private val client = OkHttpClient.Builder()
        .followRedirects(false)
        .followSslRedirects(false)
        .retryOnConnectionFailure(true)
        .readTimeout(60, TimeUnit.SECONDS)
        .writeTimeout(60, TimeUnit.SECONDS)
        .build()

    // 写入使用新连接，避免选文件期间电脑关闭闲置连接。提交后也不会自动重放。
    private val noRetryClient = client.newBuilder()
        .connectionPool(ConnectionPool(0, 1, TimeUnit.SECONDS))
        .retryOnConnectionFailure(false)
        .build()

    override fun execute(request: HttpRequest): HttpResponse {
        try {
            return perform(request)
        } catch (error: IOException) {
            if (!request.retryConnectionFailure || !retryableConnectionFailure(error)) throw mapFailure(error)
            try {
                return perform(request)
            } catch (again: Exception) {
                throw mapFailure(again)
            }
        } catch (error: Exception) {
            throw mapFailure(error)
        }
    }

    private fun perform(request: HttpRequest): HttpResponse {
        val payload = request.body
        val binary = request.binaryBody
        val body = when {
            binary != null -> binary.toRequestBody(request.headers.getValue("Content-Type").toMediaType())
            payload != null -> payload.toRequestBody(JSON)
            request.method == "POST" || request.method == "PUT" || request.method == "PATCH" ->
                ByteArray(0).toRequestBody(null)
            else -> null
        }
        val builder = Request.Builder()
            .url(request.url)
            .header("Accept", "application/json")
            .header("User-Agent", "StudyInbox-Android/0.3.0")
        request.headers.forEach { (name, value) -> builder.header(name, value) }
        val built = builder.method(request.method, body).build()
        val call = (if (request.retryConnectionFailure) client else noRetryClient).newCall(built)
        call.timeout().timeout(request.timeoutMs, TimeUnit.MILLISECONDS)
        try {
            call.execute().use { response ->
                val headers = response.headers.toMultimap()
                    .mapKeys { it.key.lowercase() }
                    .mapValues { it.value.joinToString(",") }
                return HttpResponse(response.code, response.body?.string().orEmpty(), headers)
            }
        } catch (error: Exception) {
            if (error is IOException) throw error
            throw mapFailure(error)
        }
    }

    private fun retryableConnectionFailure(error: IOException): Boolean {
        if (error is InterruptedIOException || error is UnknownHostException || error is SSLException) return false
        if (error.chainContains("CLEARTEXT") || error.chainContains("Cleartext")) return false
        return true
    }

    private fun mapFailure(error: Throwable): TransportException {
        if (error.chainContains("CLEARTEXT") || error.chainContains("Cleartext")) {
            return TransportException(TransportKind.CLEARTEXT, error)
        }
        return when (error) {
            is SocketTimeoutException -> TransportException(TransportKind.TIMEOUT, error)
            is UnknownHostException -> TransportException(TransportKind.DNS, error)
            is ConnectException -> TransportException(TransportKind.REFUSED, error)
            is SSLException -> TransportException(TransportKind.TLS, error)
            is IOException -> TransportException(TransportKind.IO, error)
            else -> TransportException(TransportKind.IO, error)
        }
    }

    private fun Throwable.chainContains(text: String): Boolean {
        var current: Throwable? = this
        while (current != null) {
            if (current.message?.contains(text, ignoreCase = true) == true) return true
            current = current.cause
        }
        return false
    }

    private companion object {
        val JSON = "application/json; charset=utf-8".toMediaType()
    }
}
