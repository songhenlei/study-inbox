package org.studyinbox.mobile.core

enum class ApiErrorKind {
    CONFIG,
    NETWORK,
    HTTP,
    PARSE,
}

class ApiException(
    val kind: ApiErrorKind,
    message: String,
    val status: Int? = null,
    cause: Throwable? = null,
) : Exception(message, cause)
