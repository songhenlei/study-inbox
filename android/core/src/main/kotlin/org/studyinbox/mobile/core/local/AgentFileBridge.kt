package org.studyinbox.mobile.core.local

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.*
import org.studyinbox.mobile.core.StudyTask
import org.studyinbox.mobile.core.apiJson
import org.studyinbox.mobile.core.rows
import java.net.URI

private val outputJson = Json { encodeDefaults = true }
private val taskFields = setOf("title", "type", "course", "start_at", "due_at", "due_date_hint", "status", "url", "url_kind")

@Serializable
data class BridgeError(val index: Int, val message: String)

@Serializable
data class BridgeResult(
    val ok: Boolean,
    @SerialName("dry_run") val dryRun: Boolean,
    val applied: Int,
    val errors: List<BridgeError>,
    val revision: Long,
    @SerialName("generated_at") val generatedAt: String,
    val version: Int = 1,
) {
    fun json(): String = outputJson.encodeToString(this)
}

class AgentFileBridge(private val book: LocalTaskBook) {
    fun state(now: String, schedule: List<JsonObject>): String = book.inspect { tables ->
        buildJsonObject {
            put("version", 1)
            put("app", "study-inbox-android")
            put("generated_at", now)
            put("revision", tables.bridgeRevision())
            put("tasks", outputJson.encodeToJsonElement(tables.tasks))
            put("ignored", flags(tables.ignored))
            put("deleted", flags(tables.deleted))
            put("schedule", JsonArray(schedule.map { row ->
                buildJsonObject {
                    for (key in listOf("id", "title", "start_at", "end_at", "location", "note", "source")) {
                        put(key, row[key] ?: JsonNull)
                    }
                }
            }))
        }.toString()
    }

    fun failure(message: String, now: String) =
        BridgeResult(false, true, 0, listOf(BridgeError(-1, message)), book.inspect { it.bridgeRevision() }, now)

    fun execute(body: String, now: String): BridgeResult = book.bridgeTransaction { tables ->
        val revision = tables.bridgeRevision()
        var index = -1
        var dryRun = false
        try {
            require(body.length <= MAX_BYTES && body.toByteArray(Charsets.UTF_8).size <= MAX_BYTES) {
                "操作文件超过 2 MiB"
            }
            val root = apiJson.parseToJsonElement(body) as? JsonObject ?: errorInput("操作文件必须是 JSON 对象")
            dryRun = when (root["dry_run"]) {
                null, JsonPrimitive(false) -> false
                JsonPrimitive(true) -> true
                else -> errorInput("dry_run 必须是布尔值")
            }
            require(root.keys.all { it in setOf("version", "dry_run", "operations") }) { "操作文件包含未知字段" }
            require(root["version"] == JsonPrimitive(1)) { "只支持 version 1" }
            val operations = root["operations"] as? JsonArray ?: errorInput("operations 必须是数组")
            require(operations.size in 1..100) { "每批需要 1 至 100 条操作" }
            operations.forEachIndexed { i, operation ->
                index = i
                apply(tables, operation as? JsonObject ?: errorInput("操作必须是对象"), now)
            }
            BridgeResult(true, dryRun, if (dryRun) 0 else operations.size, emptyList(),
                if (dryRun) revision else revision + 1, now)
        } catch (error: IllegalArgumentException) {
            val message = if (error is kotlinx.serialization.SerializationException) "操作文件不是有效的 JSON"
                else error.message ?: "操作无效"
            BridgeResult(false, dryRun, 0, listOf(BridgeError(index, message)), revision, now)
        }
    }

    private fun apply(tables: TaskTables, operation: JsonObject, now: String) {
        val name = operation.string("op")
        if (name == "task.add") {
            require(operation.keys == setOf("op", "entry")) { "task.add 需要 entry，且仅支持 op 和 entry" }
            val entry = fields(operation["entry"])
            val task = patch(StudyTask("", "manual", type = "", title = "", status = "todo",
                sourceState = "manual", createdAt = now), entry, now)
            // 文件和 Agent 的新增任务：在内容哈希前加 bridge 命名空间，避免与电脑端
            // 由同名同内容算出的 manual 任务 ID 相撞而被 task.upsert 误更新。
            val id = "manual:bridge:" + TaskIdentity.makeId(task.source, null, task.title, task.course, task.type)
            require(tables.tasks.none { it.id == id }) { "任务已存在，请用 task.update" }
            require(!TaskRules.blocked(task.copy(id = id), tables.deleted.map { it.kind to it.ref }.toSet())) {
                "任务或所属课程已彻底删除"
            }
            tables.tasks += task.copy(id = id)
            queueAgent(tables, id, now, "task.upsert", normalizedFields(task, entry.keys), entryKey = "entry")
            return
        }
        require(name in setOf("task.update", "task.ignore", "task.unignore", "task.delete")) { "不支持的操作" }
        val keys = if (name == "task.update") setOf("op", "id", "fields") else setOf("op", "id")
        require(operation.keys == keys) { "操作缺少必要字段或包含未知字段" }
        val id = operation.string("id")?.trim()?.takeIf { it.isNotEmpty() && '\u0000' !in it }
            ?: errorInput("id 必须是非空字符串")
        val position = tables.tasks.indexOfFirst { it.id == id }
        require(position >= 0) { "未找到指定任务，请重新导出状态并核对 id" }
        val task = tables.tasks[position]
        val platformSync = PlatformCatalog.get(task.source) != null && task.type in PcTaskTypes.v1
        val manual = task.source == "manual"
        when (name) {
            "task.update" -> {
                val edits = fields(operation["fields"])
                val saved = patch(task, edits, now)
                require(!platformSync || saved.type in PcTaskTypes.v1) { "平台同步任务的类型必须为作业、考试或通知" }
                tables.tasks[position] = saved
                if (manual || platformSync && edits.keys.any { it != "status" }) {
                    if (platformSync) tables.rememberAgentIdentity(task)
                    val remoteFields = normalizedFields(saved, if (manual) edits.keys else edits.keys - "status")
                    queueAgent(tables, id, now, name, remoteFields, platform = if (manual) AGENT_QUEUE else task.source)
                }
                if (platformSync && "status" in edits) queue(tables, task, "status", now, saved.status)
            }
            "task.ignore" -> {
                if (tables.ignored.none { it.kind == "task" && it.ref == id }) tables.ignored += FlagRow("task", id, now)
                if (manual) queueAgent(tables, id, now, "ignore.add")
                else if (platformSync) queue(tables, task, "ignore", now)
            }
            "task.unignore" -> {
                tables.ignored.removeAll { it.kind == "task" && it.ref == id }
                if (manual) queueAgent(tables, id, now, "ignore.remove")
                else if (platformSync) queue(tables, task, "unignore", now)
            }
            "task.delete" -> {
                tables.tasks.removeAt(position)
                tables.ignored.removeAll { it.kind == "task" && it.ref == id }
                tables.deleted += FlagRow("task", id, now)
                if (manual) queueAgent(tables, id, now, "task.delete")
                else if (platformSync) {
                    tables.discardAgentEdits(task.source, id)
                    queue(tables, task, "delete", now)
                }
            }
        }
    }

    private fun fields(element: JsonElement?): JsonObject =
        (element as? JsonObject)?.takeIf { it.isNotEmpty() && it.keys.all { key -> key in taskFields } }
            ?: errorInput("任务字段为空或含有不可写字段")

    companion object {
        const val MAX_BYTES = 2 * 1024 * 1024
        const val AGENT_QUEUE = "agent-v2"

        private fun flags(rows: List<FlagRow>) = JsonArray(rows.map {
            buildJsonObject {
                put("kind", it.kind)
                put("ref", it.ref)
                put("created_at", it.createdAt)
            }
        })

        internal fun patch(task: StudyTask, edits: JsonObject, now: String): StudyTask {
            fun value(key: String): String? = edits.string(key)
            fun field(key: String, previous: String?, read: () -> String? = { value(key) }): String? =
                if (key in edits) read() else previous
            fun normalized(key: String, normalizer: (String?) -> String?): String? {
                val raw = value(key)?.trim()?.takeIf { it.isNotEmpty() } ?: return null
                return normalizer(raw) ?: errorInput("$key 的时间格式无效")
            }
            fun text(key: String, limit: Int): String? {
                val raw = value(key) ?: return null
                require(raw.codePointCount(0, raw.length) <= limit && '\u0000' !in raw &&
                    Charsets.UTF_8.newEncoder().canEncode(raw)) { "$key 无效，长度上限为 $limit" }
                return raw.trim().takeIf { it.isNotEmpty() }
            }
            val title = field("title", task.title) { text("title", 512) }
                ?.takeIf { it.isNotEmpty() } ?: errorInput("title 必填")
            val type = field("type", task.type)
            require(type in PcTaskTypes.v1 + "course") { "type 必须为 homework、exam、notice 或 course" }
            val course = field("course", task.course) { text("course", 256) }
            val start = field("start_at", task.startAt) { normalized("start_at", TaskRules::normalizeDue) }
            val due = normalized("due_at", TaskRules::normalizeDue)
            val hint = normalized("due_date_hint", TaskRules::normalizeDateHint)
            require(due == null || hint == null) { "due_at 与 due_date_hint 不能同时设置" }
            val url = field("url", task.url) {
                text("url", 2048)?.also {
                    val uri = runCatching { URI(it) }.getOrNull()
                    require(uri?.scheme?.lowercase() in setOf("http", "https") && !uri?.host.isNullOrBlank()) {
                        "url 必须是有效的 HTTP 或 HTTPS 地址"
                    }
                }
            }
            val urlKind = field("url_kind", task.urlKind) { value("url_kind") ?: "none" }
                ?: if (url == null) "none" else "detail"
            require("url_kind" !in edits || urlKind in setOf("detail", "course", "notice", "none")) { "url_kind 无效" }
            val status = field("status", task.status)
            require(status in setOf("todo", "done", "unknown")) { "status 必须为 todo、done 或 unknown" }
            return TaskRules.applyStatus(task.copy(
                title = title, type = checkNotNull(type), course = course, startAt = start,
                dueAt = if (hint != null) null else if ("due_at" in edits) due else task.dueAt,
                dueDateHint = if (due != null) null else if ("due_date_hint" in edits) hint else task.dueDateHint,
                url = url, urlKind = urlKind,
            ), checkNotNull(status), now)
        }

        private fun normalizedFields(task: StudyTask, keys: Set<String>): JsonObject {
            val row = outputJson.encodeToJsonElement(task) as JsonObject
            return JsonObject(row.filterKeys { it in keys })
        }

        internal fun queueAgent(
            tables: TaskTables,
            id: String,
            now: String,
            name: String,
            fields: JsonObject? = null,
            entryKey: String = "fields",
            platform: String = AGENT_QUEUE,
        ) {
            val operation = buildJsonObject {
                put("op", name)
                if (name.startsWith("task.")) put("id", id)
                else {
                    put("kind", "task")
                    put("ref", id)
                }
                if (fields != null) put(entryKey, fields)
            }
            tables.enqueue(PendingOp(platform = platform, op = AGENT_QUEUE, taskId = id,
                status = operation.toString(), createdAt = now))
        }

        private fun queue(tables: TaskTables, task: StudyTask, op: String, now: String, status: String? = null) {
            tables.enqueue(PendingOp(platform = task.source, op = op, taskId = task.id, status = status, createdAt = now))
        }
    }
}

private fun JsonObject.string(key: String): String? {
    val value = get(key)
    if (value == null || value == JsonNull) return null
    if (value is JsonPrimitive && value.isString) return value.content
    errorInput("$key 必须是字符串或 null")
}

private fun errorInput(message: String): Nothing = throw IllegalArgumentException(message)
