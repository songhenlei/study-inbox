package org.studyinbox.mobile.core.local

import org.studyinbox.mobile.core.IgnoredEntry
import org.studyinbox.mobile.core.apiJson
import org.studyinbox.mobile.core.obj
import kotlinx.serialization.json.JsonObject
import org.studyinbox.mobile.core.StudyTask

data class FlagRow(val kind: String, val ref: String, val createdAt: String? = null)

data class PendingOp(
    val seq: Long = 0,
    val platform: String,
    val op: String,
    val taskId: String,
    val status: String? = null,
    val createdAt: String,
)

class TaskTables(
    val tasks: MutableList<StudyTask> = mutableListOf(),
    val ignored: MutableList<FlagRow> = mutableListOf(),
    val deleted: MutableList<FlagRow> = mutableListOf(),
    val meta: MutableMap<String, String> = mutableMapOf(),
    val ops: MutableList<PendingOp> = mutableListOf(),
) {
    fun deepCopy(): TaskTables = TaskTables(
        tasks.map { it }.toMutableList(),
        ignored.map { it.copy() }.toMutableList(),
        deleted.map { it.copy() }.toMutableList(),
        meta.toMutableMap(),
        ops.map { it.copy() }.toMutableList(),
    )
}

/** 电脑 `POST /api/device/sync` v1 接受的任务类型。雨课堂 `course` 不在其中。 */
object PcTaskTypes {
    val v1: Set<String> = setOf("homework", "exam", "notice")
}

interface TaskPersistence {
    fun load(): TaskTables
    fun save(tables: TaskTables)
}

class MemoryPersistence(initial: TaskTables = TaskTables()) : TaskPersistence {
    private var current = initial.deepCopy()

    override fun load(): TaskTables = current.deepCopy()

    override fun save(tables: TaskTables) {
        current = tables.deepCopy()
    }
}

/**
 * 手机本地库。每次修改都整表读出、在内存里按电脑端规则合并、再整表写回。
 * 任务量是课程作业规模，这样 Room 和手写 SQL 的合并语义不会分叉。
 */
class LocalTaskBook(private val persistence: TaskPersistence) {
    private val gate = Any()

    fun visibleTasks(): List<StudyTask> = read { tables ->
        val hidden = hiddenKeys(tables)
        tables.tasks.filter { task ->
            ("task" to task.id) !in hidden && ("course" to "${task.source}|${task.course.orEmpty()}") !in hidden
        }.inboxSorted()
    }

    fun task(id: String): StudyTask? = read { tables -> tables.tasks.firstOrNull { it.id == id } }

    internal fun <T> inspect(block: (TaskTables) -> T): T = read(block)

    internal fun bridgeTransaction(block: (TaskTables) -> BridgeResult): BridgeResult = synchronized(gate) {
        val tables = persistence.load()
        val result = block(tables)
        if (!result.ok || result.dryRun) return@synchronized result
        tables.meta[BRIDGE_REVISION] = result.revision.toString()
        try {
            persistence.save(tables)
            result
        } catch (_: Exception) {
            result.copy(ok = false, applied = 0, revision = result.revision - 1,
                errors = listOf(BridgeError(-1, "本地库保存失败，整批已回滚")))
        }
    }

    fun enqueueManual(id: String, now: String, name: String, fields: kotlinx.serialization.json.JsonObject? = null) {
        edit { AgentFileBridge.queueAgent(it, id, now, name, fields) }
    }

    internal fun acknowledgeAgent(op: PendingOp, saved: StudyTask?) {
        edit { tables ->
            val index = tables.tasks.indexOfFirst { it.id == op.taskId }
            tables.ops.remove(op)
            if (op.platform != AgentFileBridge.AGENT_QUEUE && index >= 0 && saved?.id == op.taskId) {
                tables.tasks[index] = overlayPendingStatus(tables, overlayAgentEdits(tables, saved))
            }
            if (tables.ops.none { it.platform == op.platform && it.taskId == op.taskId && it.op == AgentFileBridge.AGENT_QUEUE }) {
                tables.forgetAgentIdentity(op.platform, op.taskId)
            }
        }
    }

    fun revision(): Long = read { it.bridgeRevision() }

    fun taskCount(): Int = read { it.tasks.size }

    fun platformTasks(source: String): List<StudyTask> = read { tables ->
        tables.tasks.filter { it.source == source }
    }

    internal fun platformSnapshot(source: String, fetched: List<StudyTask>, now: String): List<StudyTask> = read { tables ->
        val deleted = tables.deleted.map { it.kind to it.ref }.toSet()
        val observed = fetched.asSequence()
            .filter { it.source == source && it.title.isNotBlank() && it.type in PcTaskTypes.v1 }
            .map { TaskRules.prepare(it, now) }
            .filterNot { TaskRules.blocked(it, deleted) || TaskRules.dropQuizHomework(it) }
            .associateBy { it.id }
        val cached = tables.tasks.filter { it.source == source }.map(tables::restoreAgentIdentity)
        // Fresh observations can include completed rows already pruned by the local inbox.
        val cachedIds = cached.map { it.id }.toSet()
        cached.map { task ->
            val observation = observed[task.id] ?: return@map task
            val snapshot = task.copy(status = observation.status, confirmedAt = observation.confirmedAt)
            if (task.nativeId.isNullOrBlank()) {
                snapshot.copy(title = observation.title, course = observation.course, type = observation.type)
            } else snapshot
        } + observed.values.filter { it.id !in cachedIds }
    }

    fun pendingOps(platform: String? = null): List<PendingOp> = read { tables ->
        tables.ops.filter { platform == null || it.platform == platform }.sortedBy { it.seq }
    }

    fun pendingCount(): Int = read { it.ops.size }

    fun meta(key: String): String? = read { it.meta[key] }

    fun putMeta(key: String, value: String) {
        edit { it.meta[key] = value }
    }

    fun ignoredEntries(): List<IgnoredEntry> = read { tables ->
        val titles = tables.tasks.associate { it.id to (it.title to it.course) }
        tables.ignored
            .sortedByDescending { it.createdAt.orEmpty() }
            .map { row ->
                val (title, course) = if (row.kind == "task") titles[row.ref] ?: (null to null) else null to null
                IgnoredEntry(kind = row.kind, ref = row.ref, createdAt = row.createdAt, title = title, course = course)
            }
    }

    fun upsertIncoming(items: List<StudyTask>, now: String) {
        edit { tables ->
            val deleted = tables.deleted.map { it.kind to it.ref }.toSet()
            val overrides = mutableMapOf<String, Set<String>>()
            for (raw in items) {
                if (raw.source.isBlank() || raw.title.isBlank() || raw.type.isBlank()) continue
                val prepared = TaskRules.prepare(raw, now)
                if (TaskRules.blocked(prepared, deleted)) continue
                if (TaskRules.dropQuizHomework(prepared)) continue
                val index = tables.tasks.indexOfFirst { it.id == prepared.id }
                val previous = tables.tasks.getOrNull(index)
                val explicit = overrides.getOrPut(prepared.source) {
                    tables.meta["pc.status_overrides.${prepared.source}"].orEmpty().split('\n').toSet()
                }
                val platformTask = TaskRules.merge(previous, prepared, now)
                val merged = if (previous != null && prepared.id in explicit) {
                    platformTask.copy(status = previous.status, confirmedAt = previous.confirmedAt)
                } else platformTask
                if (tables.ops.any { it.platform == prepared.source && it.taskId == prepared.id && it.op == AgentFileBridge.AGENT_QUEUE }) {
                    tables.rememberAgentIdentity(prepared)
                }
                val overlaid = overlayPendingStatus(tables, overlayAgentEdits(tables, merged))
                if (index >= 0) tables.tasks[index] = overlaid else tables.tasks += overlaid
            }
            pruneIn(tables, now)
        }
    }

    fun prune(now: String) {
        edit { pruneIn(it, now) }
    }

    fun setStatus(id: String, status: String, now: String): StudyTask? = edit { tables ->
        val index = tables.tasks.indexOfFirst { it.id == id }
        if (index < 0) return@edit null
        val saved = TaskRules.applyStatus(tables.tasks[index], status, now)
        tables.tasks[index] = saved
        saved
    }

    fun ignore(kind: String, ref: String, now: String): Boolean = edit { tables ->
        if (tables.deleted.any { it.kind == kind && it.ref == ref }) return@edit false
        if (tables.ignored.none { it.kind == kind && it.ref == ref }) {
            tables.ignored += FlagRow(kind, ref, now)
        }
        true
    }

    fun unignore(kind: String, ref: String): Int = edit { tables ->
        val before = tables.ignored.size
        tables.ignored.removeAll { it.kind == kind && it.ref == ref }
        before - tables.ignored.size
    }

    fun deleteTask(id: String, now: String): Int = edit { tables ->
        val before = tables.tasks.size
        for (op in tables.ops.filter { it.taskId == id && it.op == AgentFileBridge.AGENT_QUEUE && it.platform != AgentFileBridge.AGENT_QUEUE }) {
            tables.discardAgentEdits(op.platform, id)
        }
        tables.tasks.removeAll { it.id == id }
        tables.ignored.removeAll { it.kind == "task" && it.ref == id }
        if (tables.deleted.none { it.kind == "task" && it.ref == id }) {
            tables.deleted += FlagRow("task", id, now)
        }
        before - tables.tasks.size
    }

    fun enqueue(op: PendingOp) {
        edit { it.enqueue(op) }
    }

    /**
     * 清掉已经推到电脑的操作。
     * 仍留在本地的非 v1 任务（雨课堂 `course`）的操作不能清，电脑不接收它们。
     */
    fun clearOps(platform: String) {
        edit { tables ->
            val keep = tables.tasks
                .filter { it.source == platform && it.type !in PcTaskTypes.v1 }
                .map { it.id }
                .toSet()
            tables.ops.removeAll { it.platform == platform && it.taskId !in keep && it.op != AgentFileBridge.AGENT_QUEUE }
        }
    }

    /**
     * 用电脑合并后的作业、考试、通知替换本地这三类记录，并套用返回的忽略/删除。
     * 以电脑返回为准，不再套用本地 done 保护。`course` 等 v1 不接收的行留在手机上。
     */
    fun replacePlatform(
        source: String,
        items: List<StudyTask>,
        ignoredIds: List<String>,
        deletedIds: List<String>,
        now: String,
        unseededEditIds: Set<String> = emptySet(),
        sentOps: List<PendingOp> = emptyList(),
        statusOverrides: List<String> = emptyList(),
    ) {
        edit { tables ->
            tables.meta["pc.status_overrides.$source"] = statusOverrides.joinToString("\n")
            val deleted = deletedIds.toSet()
            val received = items.filter { it.source == source && it.id.isNotBlank() && it.type in PcTaskTypes.v1 }
            val receivedIds = received.map { it.id }.toSet()
            val retainedEditIds = unseededEditIds - receivedIds - deleted
            val keepIds = tables.tasks
                .filter { it.source == source && (it.type !in PcTaskTypes.v1 || it.id in retainedEditIds) }
                .map { it.id }
                .toSet()
            val replacedIds = tables.tasks
                .filter { it.source == source && it.id !in keepIds }
                .map { it.id }
                .toSet()
            tables.tasks.removeAll { it.source == source && it.id !in keepIds }
            val pendingIgnoreIds = tables.ops.filter {
                it.platform == source && it.taskId in unseededEditIds && it.op in setOf("ignore", "unignore")
            }.map { it.taskId }.toSet()
            val keepIgnored = keepIds + (pendingIgnoreIds - deleted)
            tables.ignored.removeAll { row ->
                row.kind == "task" && row.ref !in keepIgnored && (row.ref in replacedIds || row.ref.startsWith("$source:"))
            }
            tables.deleted.removeAll { row ->
                row.kind == "task" && row.ref !in keepIds && (row.ref in replacedIds || row.ref.startsWith("$source:"))
            }
            tables.ops.removeAll(sentOps.toSet())
            for (raw in received) {
                if (raw.id in keepIds || raw.id in deleted) continue
                val row = overlayAgentEdits(tables, TaskRules.prepare(raw, now).copy(id = raw.id))
                tables.tasks += overlayPendingStatus(tables, row)
            }
            for (id in ignoredIds.distinct()) {
                if (id in keepIgnored) continue
                if (tables.ignored.none { it.kind == "task" && it.ref == id }) {
                    tables.ignored += FlagRow("task", id, now)
                }
            }
            for (id in deletedIds.distinct()) {
                if (id in keepIds) continue
                tables.discardAgentEdits(source, id)
                tables.ops.removeAll { it.platform == source && it.taskId == id }
                tables.tasks.removeAll { it.id == id }
                tables.ignored.removeAll { it.kind == "task" && it.ref == id }
                if (tables.deleted.none { it.kind == "task" && it.ref == id }) {
                    tables.deleted += FlagRow("task", id, now)
                }
            }
        }
    }

    fun recordSync(platform: String, state: String, count: Int?, error: String?, now: String, success: Boolean) {
        edit { tables ->
            tables.meta["sync.$platform.state"] = state
            tables.meta["sync.$platform.last_attempt"] = now
            if (count != null) tables.meta["sync.$platform.count"] = count.toString()
            if (error.isNullOrBlank()) tables.meta.remove("sync.$platform.error") else tables.meta["sync.$platform.error"] = error
            if (success) tables.meta["sync.$platform.last_success"] = now
        }
    }

    private fun overlayAgentEdits(tables: TaskTables, task: StudyTask): StudyTask =
        tables.ops.asSequence().filter { it.platform == task.source && it.taskId == task.id && it.op == AgentFileBridge.AGENT_QUEUE }
            .fold(task) { row, op ->
                val fields = (apiJson.parseToJsonElement(checkNotNull(op.status)) as JsonObject).obj("fields")
                if (fields == null) row else AgentFileBridge.patch(row, fields, op.createdAt)
            }

    private fun overlayPendingStatus(tables: TaskTables, task: StudyTask): StudyTask {
        val op = tables.ops.lastOrNull { it.platform == task.source && it.taskId == task.id && it.op == "status" }
        return if (op?.status != null) TaskRules.applyStatus(task, op.status, op.createdAt) else task
    }

    private fun pruneIn(tables: TaskTables, now: String) {
        val ignoredTasks = tables.ignored.filter { it.kind == "task" }.map { it.ref }.toSet()
        val ignoredCourses = tables.ignored.filter { it.kind == "course" }.map { it.ref }.toSet()
        val remove = TaskRules.idsToPrune(tables.tasks, ignoredTasks, ignoredCourses, now)
        if (remove.isNotEmpty()) tables.tasks.removeAll { it.id in remove }
    }

    private fun hiddenKeys(tables: TaskTables): Set<Pair<String, String>> =
        (tables.ignored + tables.deleted).map { it.kind to it.ref }.toSet()

    private fun <T> read(block: (TaskTables) -> T): T = synchronized(gate) { block(persistence.load()) }

    private fun <T> edit(block: (TaskTables) -> T): T = synchronized(gate) {
        val tables = persistence.load()
        val tasks = tables.tasks.toSet()
        val ignored = tables.ignored.toSet()
        val deleted = tables.deleted.toSet()
        val result = block(tables)
        if (tasks != tables.tasks.toSet() || ignored != tables.ignored.toSet() || deleted != tables.deleted.toSet()) {
            tables.meta[BRIDGE_REVISION] = (tables.bridgeRevision() + 1).toString()
        }
        persistence.save(tables)
        result
    }
}

private const val BRIDGE_REVISION = "bridge.revision"

internal fun TaskTables.bridgeRevision(): Long = meta[BRIDGE_REVISION]?.toLongOrNull() ?: 0L

internal fun TaskTables.enqueue(op: PendingOp) {
    val seq = (ops.maxOfOrNull { it.seq } ?: 0L) + 1L
    ops += op.copy(seq = seq)
}

private fun List<StudyTask>.inboxSorted(): List<StudyTask> =
    sortedWith(compareBy<StudyTask> { it.dueAt == null }.thenBy { it.dueAt ?: "" }.thenBy { it.id })
