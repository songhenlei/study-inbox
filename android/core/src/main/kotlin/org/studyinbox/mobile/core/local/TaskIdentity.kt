package org.studyinbox.mobile.core.local

import java.security.MessageDigest
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import org.studyinbox.mobile.core.StudyTask
import org.studyinbox.mobile.core.apiJson
import org.studyinbox.mobile.core.text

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

internal fun TaskTables.rememberAgentIdentity(task: StudyTask) {
    if (!task.nativeId.isNullOrBlank() ||
        task.id != TaskIdentity.makeId(task.source, null, task.title, task.course, task.type)
    ) return
    meta.putIfAbsent(agentIdentityKey(task.source, task.id), buildJsonObject {
        put("title", task.title)
        put("course", task.course)
        put("type", task.type)
    }.toString())
}

internal fun TaskTables.restoreAgentIdentity(task: StudyTask): StudyTask {
    val raw = meta[agentIdentityKey(task.source, task.id)] ?: return task
    val fields = apiJson.parseToJsonElement(raw).jsonObject
    return task.copy(title = checkNotNull(fields.text("title")), course = fields.text("course"),
        type = checkNotNull(fields.text("type")))
}

internal fun TaskTables.discardAgentEdits(source: String, id: String) {
    ops.removeAll { it.platform == source && it.taskId == id && it.op == AgentFileBridge.AGENT_QUEUE }
    forgetAgentIdentity(source, id)
}

internal fun TaskTables.forgetAgentIdentity(source: String, id: String) {
    meta.remove(agentIdentityKey(source, id))
}

private fun agentIdentityKey(source: String, id: String) = "bridge.identity.$source.$id"
