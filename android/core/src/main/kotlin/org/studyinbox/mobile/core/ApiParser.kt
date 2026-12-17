package org.studyinbox.mobile.core

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.decodeFromJsonElement

internal val apiJson = Json {
    ignoreUnknownKeys = true
    isLenient = false
    coerceInputValues = true
}

object ApiParser {
    fun parseHealth(body: String): Boolean {
        val parsed = decode(body, "健康检查") { apiJson.decodeFromString(HealthBody.serializer(), it) }
        return parsed.ok
    }

    internal fun parseRevision(body: String): RevisionBody =
        decode(body, "数据版本") { apiJson.decodeFromString(RevisionBody.serializer(), it) }

    fun parseTasks(body: String): List<StudyTask> {
        val element = element(body, "事务列表")
        if (element !is JsonArray) fail("服务返回的事务列表格式不正确")
        return element.mapIndexed { index, item ->
            if (item !is JsonObject) fail("事务列表第 ${index + 1} 条不是对象")
            val task = try {
                apiJson.decodeFromJsonElement(StudyTask.serializer(), item)
            } catch (error: Exception) {
                fail("事务列表第 ${index + 1} 条缺少必要字段")
            }
            if (task.id.isBlank() || task.title.isBlank() || task.source.isBlank() ||
                task.type.isBlank() || task.status.isBlank()
            ) {
                fail("事务列表第 ${index + 1} 条缺少必要字段")
            }
            task
        }
    }

    fun parseTask(body: String): StudyTask {
        val task = decode(body, "事务") { apiJson.decodeFromString(StudyTask.serializer(), it) }
        if (task.id.isBlank() || task.title.isBlank()) fail("服务返回的事务缺少必要字段")
        return task
    }

    fun parseAdapters(body: String): List<PlatformAdapter> {
        val element = element(body, "平台列表")
        if (element !is JsonArray) fail("服务返回的平台列表格式不正确")
        return element.mapIndexed { index, item ->
            if (item !is JsonObject) fail("平台列表第 ${index + 1} 条不是对象")
            val adapter = try {
                apiJson.decodeFromJsonElement(PlatformAdapter.serializer(), item)
            } catch (error: Exception) {
                fail("平台列表第 ${index + 1} 条缺少必要字段")
            }
            if (adapter.platform.isBlank()) fail("平台列表第 ${index + 1} 条缺少平台代码")
            adapter
        }
    }

    fun parseIgnored(body: String): List<IgnoredEntry> {
        val parsed = decode(body, "已忽略列表") { apiJson.decodeFromString(IgnoredListBody.serializer(), it) }
        return parsed.items.filter { it.kind.isNotBlank() && it.ref.isNotBlank() }
    }

    fun parseSync(body: String): SyncResult {
        val parsed = decode(body, "同步结果") { apiJson.decodeFromString(SyncResult.serializer(), it) }
        if (parsed.synced < 0) fail("服务返回的同步条数异常")
        return parsed
    }

    fun countArray(body: String): Int {
        val element = element(body, "列表")
        if (element !is JsonArray) fail("服务返回的列表格式不正确")
        return element.size
    }

    fun countCourses(body: String): Int {
        val element = element(body, "网课")
        if (element !is JsonObject) fail("网课数据格式不正确")
        val courses = element["courses"] ?: return 0
        if (courses !is JsonArray) fail("网课数据格式不正确")
        return courses.size
    }

    fun messageForStatus(status: Int, body: String): String {
        val detail = runCatching { readDetail(body) }.getOrNull()?.trim()?.take(180)
        if (!detail.isNullOrEmpty()) return detail
        return when (status) {
            400 -> "请求无效"
            401 -> "登录已失效，请在电脑上重新登录后再同步"
            403 -> "服务拒绝了这次操作。请用 start.cmd lan 启动，并在同一网络访问"
            404 -> "没有找到对应的数据"
            409 -> "操作冲突，请稍后重试"
            502 -> "平台适配器执行失败，请检查电脑上的登录状态"
            503 -> "服务暂时不可用，请稍后重试"
            504 -> "同步超时，请稍后重试"
            else -> "服务返回 HTTP $status"
        }
    }

    fun taskIdJson(id: String): String = apiJson.encodeToString(TaskIdBody.serializer(), TaskIdBody(id))

    private fun readDetail(body: String): String? {
        if (body.isBlank()) return null
        val element = runCatching { apiJson.parseToJsonElement(body) }.getOrNull() ?: return null
        if (element !is JsonObject) return null
        return when (val detail = element["detail"]) {
            is JsonPrimitive -> detail.contentOrNull
            is JsonObject -> {
                val message = (detail["message"] as? JsonPrimitive)?.contentOrNull?.trim()?.takeIf { it.isNotEmpty() }
                if (message != null) {
                    message
                } else {
                    when ((detail["code"] as? JsonPrimitive)?.contentOrNull) {
                        "permanently_deleted" -> "这条记录已被彻底删除，无法恢复"
                        "manual_deadline_conflict" -> "截止时间与你在电脑上改过的时间冲突"
                        else -> null
                    }
                }
            }
            is JsonArray -> "请求格式不正确"
            else -> null
        }
    }

    private fun element(body: String, name: String): JsonElement =
        try {
            apiJson.parseToJsonElement(body)
        } catch (error: Exception) {
            fail("服务返回的${name}无法识别")
        }

    private inline fun <T> decode(body: String, name: String, parse: (String) -> T): T =
        try {
            parse(body)
        } catch (error: ApiException) {
            throw error
        } catch (error: Exception) {
            fail("服务返回的${name}无法识别")
        }

    private fun fail(message: String): Nothing = throw ApiException(ApiErrorKind.PARSE, message)
}
