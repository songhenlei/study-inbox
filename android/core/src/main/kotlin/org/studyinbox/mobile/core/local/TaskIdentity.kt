package org.studyinbox.mobile.core.local

import java.security.MessageDigest

/**
 * 与 `core/store.py` 的 `make_id` 一致。
 * `native_id` 非空时是 `source:native_id`；否则对 `json.dumps([source, title, course, type])` 取 SHA1 前 12 位。
 * Python `json.dumps` 默认 `ensure_ascii=True`，分隔符是 `", "`。
 */
object TaskIdentity {
    fun makeId(source: String, nativeId: String?, title: String, course: String?, type: String): String {
        if (!nativeId.isNullOrBlank()) return "$source:$nativeId"
        val payload = pythonJsonArray(listOf(source, title, course.orEmpty(), type))
        return sha1Hex(payload).take(12)
    }

    fun sha1Hex(text: String): String {
        val digest = MessageDigest.getInstance("SHA-1").digest(text.toByteArray(Charsets.UTF_8))
        return digest.joinToString("") { "%02x".format(it) }
    }

    internal fun pythonJsonArray(values: List<String>): String =
        values.joinToString(prefix = "[", postfix = "]", separator = ", ") { pythonJsonString(it) }

    internal fun pythonJsonString(value: String): String = buildString {
        append('"')
        value.forEach { ch ->
            when (ch) {
                '"' -> append("\\\"")
                '\\' -> append("\\\\")
                '\b' -> append("\\b")
                '\u000C' -> append("\\f")
                '\n' -> append("\\n")
                '\r' -> append("\\r")
                '\t' -> append("\\t")
                else -> {
                    val code = ch.code
                    if (code < 0x20 || code >= 0x7f) append("\\u%04x".format(code)) else append(ch)
                }
            }
        }
        append('"')
    }
}
