package org.studyinbox.mobile.core

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.longOrNull
import java.net.URLEncoder

/**
 * 对接现有 FastAPI / Rust 网关。手机端不发送 Origin，避免被写成「非本机页面」。
 * 局域网写入要先在电脑上执行 `start.cmd lan`。
 */
class InboxRepository(
    private val transport: HttpTransport,
    private val baseUrl: () -> String,
) {
    fun configuredRaw(): String = baseUrl().trim()

    fun probe(token: String = ""): ConnectionReport {
        val headers = pcTokenHeaders(token)
        val health = send("GET", "/api/health", timeoutMs = 8_000, headers = headers)
        if (!ApiParser.parseHealth(health.body)) {
            throw ApiException(ApiErrorKind.HTTP, "服务已响应，但健康检查未通过", health.status)
        }
        val demo = health.headers["x-study-inbox-demo"] == "1"
        val overview = try {
            send("GET", "/api/device/overview", timeoutMs = 8_000, headers = headers)
        } catch (error: ApiException) {
            when (error.status) {
                401 -> {
                    val message = if (token.isBlank()) {
                        "已连上电脑，但需要同步令牌。请在电脑端设置或启动窗口复制同步令牌后填入。"
                    } else {
                        "电脑要求提供同步令牌，请检查设置中的同步令牌后重试。"
                    }
                    throw ApiException(ApiErrorKind.HTTP, message, 401, error)
                }
                403 -> throw ApiException(ApiErrorKind.HTTP, "同步令牌无效，请核对电脑端显示的同步令牌。", 403, error)
                404 -> throw ApiException(ApiErrorKind.HTTP, "电脑端版本太旧，请更新电脑端", 404, error)
                else -> throw error
            }
        }
        val overviewVersion = runCatching {
            (apiJson.parseToJsonElement(overview.body) as? JsonObject)
                ?.get("revision")?.let { (it as? JsonPrimitive)?.longOrNull }
        }.getOrNull()
        val revision = try {
            ApiParser.parseRevision(send("GET", "/api/revision", timeoutMs = 8_000, headers = headers).body)
        } catch (error: ApiException) {
            if (error.status in setOf(401, 403)) throw error
            null
        }
        return ConnectionReport(
            demo = demo,
            rev = revision?.rev,
            storeVersion = revision?.storeVersion ?: overviewVersion,
        )
    }

    fun tasks(): List<StudyTask> = ApiParser.parseTasks(send("GET", "/api/tasks").body)

    fun adapters(): List<PlatformAdapter> = ApiParser.parseAdapters(send("GET", "/api/adapters").body)

    fun ignored(): List<IgnoredEntry> = ApiParser.parseIgnored(send("GET", "/api/ignore").body)

    fun overview(): OverviewStats = OverviewStats(
        grades = countOrNull("/api/grades") { ApiParser.countArray(it) },
        onlineCourses = countOrNull("/api/online-courses") { ApiParser.countCourses(it) },
        timetableEntries = countOrNull("/api/timetable") { ApiParser.countArray(it) },
    )

    fun patchStatus(id: String, status: String): StudyTask {
        if (status != "todo" && status != "done" && status != "unknown") {
            throw ApiException(ApiErrorKind.CONFIG, "无法更新成这个状态")
        }
        val response = send("PATCH", "/api/tasks/${encodePath(id)}", body = """{"status":"$status"}""")
        return ApiParser.parseTask(response.body)
    }

    fun ignoreTask(id: String) {
        send("POST", "/api/ignore", body = ApiParser.taskIdJson(id))
    }

    fun deleteTask(id: String) {
        send("POST", "/api/delete", body = ApiParser.taskIdJson(id))
    }

    fun restore(entry: IgnoredEntry) {
        when (entry.kind) {
            "task" -> send("DELETE", "/api/ignore", query = mapOf("task_id" to entry.ref))
            "course" -> {
                val (source, course) = entry.courseParts()
                    ?: throw ApiException(ApiErrorKind.PARSE, "课程记录格式无法识别")
                send("DELETE", "/api/ignore", query = mapOf("source" to source, "course" to course))
            }
            else -> throw ApiException(ApiErrorKind.CONFIG, "手机上暂不能恢复这类记录")
        }
    }

    fun sync(platform: String): SyncResult {
        if (platform.isBlank() || platform.any { !it.isLetterOrDigit() && it != '_' && it != '-' }) {
            throw ApiException(ApiErrorKind.CONFIG, "平台代码无效")
        }
        val response = send("POST", "/api/sync/${encodePath(platform)}", timeoutMs = 240_000)
        return ApiParser.parseSync(response.body)
    }

    private fun countOrNull(path: String, parse: (String) -> Int): Int? = try {
        parse(send("GET", path).body)
    } catch (error: ApiException) {
        null
    }

    private fun send(
        method: String,
        path: String,
        body: String? = null,
        query: Map<String, String> = emptyMap(),
        timeoutMs: Long = 12_000,
        headers: Map<String, String> = emptyMap(),
    ): HttpResponse {
        val response = try {
            transport.execute(HttpRequest(method, url(path, query), body, timeoutMs, headers))
        } catch (error: TransportException) {
            throw error.toApi()
        }
        if (response.status !in 200..299) {
            throw ApiException(
                ApiErrorKind.HTTP,
                ApiParser.messageForStatus(response.status, response.body),
                response.status,
            )
        }
        return response
    }

    private fun url(path: String, query: Map<String, String>): String {
        val origin = origin()
        val suffix = if (query.isEmpty()) {
            ""
        } else {
            query.entries.joinToString("&", prefix = "?") { (key, value) ->
                encodeQuery(key) + "=" + encodeQuery(value)
            }
        }
        return origin + path + suffix
    }

    private fun origin(): String {
        val raw = configuredRaw()
        if (raw.isEmpty()) throw ApiException(ApiErrorKind.CONFIG, "请先在设置中填写电脑上的服务地址")
        return when (val parsed = ServerAddress.normalize(raw)) {
            is AddressResult.Ok -> parsed.origin
            is AddressResult.Invalid -> throw ApiException(ApiErrorKind.CONFIG, parsed.message)
        }
    }

    private fun TransportException.toApi(): ApiException {
        val message = when (kind) {
            TransportKind.DNS -> "找不到服务器。请检查地址是否写对，以及手机和电脑是否在同一网络。"
            TransportKind.REFUSED -> "无法连接。请确认电脑已运行 start.cmd lan，并且端口可以访问。"
            TransportKind.TIMEOUT -> "连接超时。请确认电脑没有休眠，且手机能访问该地址。"
            TransportKind.TLS -> "安全连接失败。局域网服务一般使用 http:// 而不是 https://。"
            TransportKind.CLEARTEXT -> "系统拦截了明文 HTTP。请重新安装当前版本后再试。"
            TransportKind.IO -> "网络中断。请检查 Wi-Fi 后重试。"
        }
        return ApiException(ApiErrorKind.NETWORK, message, cause = this)
    }
}

internal fun encodePath(value: String): String = URLEncoder.encode(value, Charsets.UTF_8).replace("+", "%20")

internal fun encodeQuery(value: String): String = URLEncoder.encode(value, Charsets.UTF_8)
