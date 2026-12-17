package org.studyinbox.mobile.core

data class HttpRequest(
    val method: String,
    val url: String,
    val body: String? = null,
    val timeoutMs: Long = 12_000,
    val headers: Map<String, String> = emptyMap(),
    val retryConnectionFailure: Boolean = true,
    val binaryBody: ByteArray? = null,
)

data class HttpResponse(
    val status: Int,
    val body: String,
    val headers: Map<String, String> = emptyMap(),
)

enum class TransportKind {
    DNS,
    REFUSED,
    TIMEOUT,
    TLS,
    CLEARTEXT,
    IO,
}

class TransportException(
    val kind: TransportKind,
    cause: Throwable? = null,
) : Exception(cause)

interface HttpTransport {
    fun execute(request: HttpRequest): HttpResponse
}
