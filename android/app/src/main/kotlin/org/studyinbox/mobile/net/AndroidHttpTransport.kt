package org.studyinbox.mobile.net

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
import java.net.ConnectException
import java.net.SocketTimeoutException
import java.net.UnknownHostException
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLException

/** 不附加 Origin。局域网写入依赖服务端对「没有 Origin」的本机/LAN 客户端放行。 */
class AndroidHttpTransport : HttpTransport {
    private val client = OkHttpClient.Builder()
        .followRedirects(false)
        .followSslRedirects(false)
        .retryOnConnectionFailure(false)
        .build()

    override fun execute(request: HttpRequest): HttpResponse {
        val payload = request.body
        val body = when {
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
        val call = client.newCall(built)
        call.timeout().timeout(request.timeoutMs, TimeUnit.MILLISECONDS)
        try {
            call.execute().use { response ->
                val headers = response.headers.toMultimap()
                    .mapKeys { it.key.lowercase() }
                    .mapValues { it.value.joinToString(",") }
                return HttpResponse(response.code, response.body?.string().orEmpty(), headers)
            }
        } catch (error: Exception) {
            throw mapFailure(error)
        }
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
