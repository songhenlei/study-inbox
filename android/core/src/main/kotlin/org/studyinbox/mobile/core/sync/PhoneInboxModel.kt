package org.studyinbox.mobile.core.sync

import java.util.concurrent.atomic.AtomicLong
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.studyinbox.mobile.core.AddressResult
import org.studyinbox.mobile.core.ApiException
import org.studyinbox.mobile.core.AppState
import org.studyinbox.mobile.core.Connection
import org.studyinbox.mobile.core.HttpTransport
import org.studyinbox.mobile.core.IgnoredEntry
import org.studyinbox.mobile.core.InboxRepository
import org.studyinbox.mobile.core.LoadPhase
import org.studyinbox.mobile.core.PlatformAdapter
import org.studyinbox.mobile.core.ServerAddress
import org.studyinbox.mobile.core.StudyTask
import org.studyinbox.mobile.core.SyncProgress
import org.studyinbox.mobile.core.SyncSnapshot
import org.studyinbox.mobile.core.TaskQuery
import org.studyinbox.mobile.core.local.LocalTaskBook
import org.studyinbox.mobile.core.local.AgentFileBridge
import org.studyinbox.mobile.core.local.TaskRules
import org.studyinbox.mobile.core.local.PendingOp
import org.studyinbox.mobile.core.local.PcTaskTypes
import org.studyinbox.mobile.core.local.PlatformCatalog
import org.studyinbox.mobile.core.sourceLabel
import kotlin.coroutines.cancellation.CancellationException

data class PcSettings(val address: String, val token: String)

interface PlatformSessions {
    fun loggedIn(platform: String): Boolean
    fun markLoggedIn(platform: String) {}
    fun markLoggedOut(platform: String) {}
}

interface PlatformFetcher {
    fun fetch(platform: String, now: String): FetchResult
}

sealed class FetchResult {
    data class Tasks(val items: List<StudyTask>, val note: String? = null) : FetchResult()
    data class Failure(val state: String, val message: String) : FetchResult()
}

/** 手机进程内共享，避免界面同步和 WorkManager 同时写同一批任务。 */
object SyncGate {
    val mutex = Mutex()
}

/**
 * B 版数据源：本地库 + 本机适配器。电脑地址可选，只用于 `POST /api/device/sync`。
 */
class PhoneInboxModel(
    private val book: LocalTaskBook,
    private val sessions: PlatformSessions,
    private val fetcher: PlatformFetcher,
    private val transport: HttpTransport,
    private val pcSettings: () -> PcSettings,
    private val deviceId: String,
    private val clockMillis: () -> Long = { System.currentTimeMillis() },
) {
    private val probeGeneration = AtomicLong()
    private val _state = MutableStateFlow(pcSettings().let { settings ->
        AppState(
            baseUrl = (ServerAddress.normalize(settings.address) as? AddressResult.Ok)?.origin.orEmpty(),
            connection = Connection.LocalOnly,
            tasksPhase = LoadPhase.Loading,
            deviceId = deviceId,
            agentToken = settings.token,
            agentTokenSet = settings.token.isNotBlank(),
        )
    })
    val state: StateFlow<AppState> = _state.asStateFlow()

    suspend fun bootstrap() {
        reloadLocal()
        probePc(showChecking = false)
        if (PlatformCatalog.ALL.any { sessions.loggedIn(it.id) }) {
            syncAll(announceEmpty = false)
        }
    }

    suspend fun onPcChanged() {
        reloadLocal()
        probePc(showChecking = true)
    }

    fun setQuery(query: TaskQuery) = update { it.copy(query = query) }

    fun selectTask(id: String?) = update { it.copy(selectedId = id) }

    fun showNotice(message: String) = update { it.copy(notice = message) }

    fun consumeNotice(shown: String) = update { current ->
        if (current.notice == shown) current.copy(notice = null) else current
    }

    fun onLoginFinished(platform: String) {
        sessions.markLoggedIn(platform)
        reloadLocal()
    }

    fun clearLogin(platform: String) {
        sessions.markLoggedOut(platform)
        reloadLocal()
        showNotice("已清除${sourceLabel(platform)}在本机的登录标记")
    }

    suspend fun refreshTasks(fromPull: Boolean = false) {
        if (fromPull) syncAll(announceEmpty = true, fromPull = true) else reloadLocal()
    }

    fun refreshPlatforms() {
        reloadLocal()
    }

    fun refreshIgnored() {
        reloadLocal()
    }

    suspend fun setStatus(id: String, status: String): Boolean = exclusive(false) {
        update { it.copy(busyTaskId = id) }
        val now = now()
        val saved = book.setStatus(id, status, now)
        if (saved == null) {
            update { it.copy(notice = "没有找到这条事务") }
            return@exclusive false
        }
        enqueue(saved.source, PendingOp(platform = saved.source, op = "status", taskId = id, status = status, createdAt = now))
        reloadLocal()
        update { it.copy(notice = if (status == "done") "已标记完成" else "已标为未完成") }
        true
    }

    suspend fun ignoreTask(id: String): Boolean = exclusive(false) {
        update { it.copy(busyTaskId = id) }
        val found = findTask(id)
        if (found == null) {
            update { it.copy(notice = "没有找到这条事务") }
            return@exclusive false
        }
        val now = now()
        if (!book.ignore("task", id, now)) {
            update { it.copy(notice = "这条已经彻底删除，不能再忽略") }
            return@exclusive false
        }
        enqueue(found.source, PendingOp(platform = found.source, op = "ignore", taskId = id, createdAt = now))
        reloadLocal()
        update { it.copy(selectedId = null, notice = "已忽略，可在「已忽略」中恢复") }
        true
    }

    suspend fun deleteTask(id: String): Boolean = exclusive(false) {
        update { it.copy(busyTaskId = id) }
        val found = findTask(id)
        val now = now()
        book.deleteTask(id, now)
        if (found != null) {
            enqueue(found.source, PendingOp(platform = found.source, op = "delete", taskId = id, createdAt = now))
        }
        reloadLocal()
        update { it.copy(selectedId = null, notice = "已彻底删除") }
        true
    }

    suspend fun restore(entry: IgnoredEntry): Boolean = exclusive(false) {
        if (entry.kind != "task" && entry.kind != "course") {
            update { it.copy(notice = "手机上暂不能恢复这类记录") }
            return@exclusive false
        }
        book.unignore(entry.kind, entry.ref)
        if (entry.kind == "task") {
            val prefix = entry.ref.substringBefore(':')
            val source = PlatformCatalog.get(prefix)?.id ?: findTask(entry.ref)?.source.orEmpty()
            val now = now()
            enqueue(source, PendingOp(platform = source, op = "unignore", taskId = entry.ref, createdAt = now))
        }
        reloadLocal()
        update { it.copy(notice = "已恢复") }
        true
    }

    suspend fun syncPlatform(platform: String) = exclusive(Unit) {
        val name = sourceLabel(platform)
        update { it.copy(sync = SyncProgress(true, "正在同步 $name", emptyList())) }
        val line = syncOne(platform)
        update { it.copy(sync = SyncProgress(false, "同步结束", listOf(line))) }
        reloadLocal()
    }

    suspend fun syncAll(announceEmpty: Boolean = true, fromPull: Boolean = false) = exclusive(Unit) {
        if (fromPull) update { it.copy(refreshing = true) }
        val manual = pushAgentEdits(AgentFileBridge.AGENT_QUEUE)
        val targets = PlatformCatalog.ALL.filter { sessions.loggedIn(it.id) }
        if (targets.isEmpty()) {
            if (announceEmpty || manual != null) {
                update {
                    it.copy(sync = SyncProgress(false, "同步结束", listOf(manual ?: "请先在「设置 → 平台」登录。")))
                }
            }
            reloadLocal()
            return@exclusive
        }
        val lines = listOfNotNull(manual).toMutableList()
        targets.forEachIndexed { index, spec ->
            update { it.copy(sync = SyncProgress(true, "正在同步 ${spec.label}（${index + 1}/${targets.size}）", lines.toList())) }
            lines += syncOne(spec.id)
            update { it.copy(sync = SyncProgress(true, "正在同步", lines.toList())) }
        }
        update { it.copy(sync = SyncProgress(false, "同步结束", lines.toList())) }
        reloadLocal()
    }

    private suspend fun syncOne(platform: String): String {
        val name = sourceLabel(platform)
        val now = now()
        if (!sessions.loggedIn(platform)) {
            book.recordSync(platform, "idle", null, null, now, success = false)
            return "$name：未登录"
        }
        book.recordSync(platform, "running", null, null, now, success = false)
        val result = try {
            withContext(Dispatchers.IO) { fetcher.fetch(platform, now) }
        } catch (error: CancellationException) {
            throw error
        } catch (error: Exception) {
            FetchResult.Failure("error", error.message ?: "同步失败")
        }
        return when (result) {
            is FetchResult.Failure -> {
                if (result.state == "needs_reauth") sessions.markLoggedOut(platform)
                book.recordSync(platform, result.state, null, result.message, now(), success = false)
                "$name：${result.message}"
            }
            is FetchResult.Tasks -> {
                book.upsertIncoming(result.items, now())
                val count = book.platformTasks(platform).size
                book.recordSync(platform, "ok", count, null, now(), success = true)
                val note = result.note?.let { "（$it）" }.orEmpty()
                "$name：本地 $count 条$note${pushPc(platform, result.items)}"
            }
        }
    }

    private suspend fun pushPc(platform: String, fetched: List<StudyTask>): String {
        val settings = pcSettings()
        if (settings.address.isBlank()) return " · 未配置电脑，只保存在手机"
        val nowMillis = clockMillis()
        val stamp = now()
        val fetchedIdentity = fetched.associateBy { TaskRules.prepare(it, stamp).id }
        val snapshot = book.platformSnapshot(platform).map { task ->
            val original = fetchedIdentity[task.id]
            // Hash IDs are validated against snapshot identity fields before the Agent patch is applied.
            if (task.nativeId.isNullOrBlank() && original != null) {
                task.copy(title = original.title, course = original.course, type = original.type)
            } else task
        }
        val client = DeviceSyncClient(transport, { settings.address }, { settings.token })
        val pending = book.pendingOps(platform)
        val draft = client.requestFor(
            deviceId = deviceId,
            platform = platform,
            items = snapshot,
            ops = pending,
            millis = nowMillis,
        )
        // Older queued edits may lack their original hash fields. Wait for a valid
        // snapshot before sending v1 operations that require the target to exist.
        val snapshotIds = draft.items.map { it.id }.toSet()
        val editedIds = pending.filter { it.op == AgentFileBridge.AGENT_QUEUE }.map { it.taskId }.toSet()
        val unseededEditIds = snapshot.filter { it.type in PcTaskTypes.v1 && it.id in editedIds && it.id !in snapshotIds }
            .map { it.id }.toSet()
        val request = draft.copy(ops = draft.ops.filter { it.id !in unseededEditIds })
        val sentIds = request.ops.map { it.id }.toSet()
        val sentOps = pending.filter { it.op != AgentFileBridge.AGENT_QUEUE && it.taskId in sentIds }
        return try {
            val response = withContext(Dispatchers.IO) {
                client.push(request)
            }
            book.replacePlatform(platform, response.items, response.ignored, response.deleted, now(), unseededEditIds, sentOps)
            book.putMeta("pc.revision.$platform", response.revision.toString())
            " · 已同步到电脑" + pushAgentEdits(platform)?.let { " · $it" }.orEmpty()
        } catch (error: ApiException) {
            " · 电脑未同步：${error.message} 本地数据还在。"
        }
    }

    private suspend fun pushAgentEdits(platform: String): String? {
        val settings = pcSettings()
        if (settings.address.isBlank()) return null
        return try {
            val count = withContext(Dispatchers.IO) {
                AgentTaskSync(transport, book).push(platform, settings.address, settings.token)
            }
            if (count > 0) "已同步 $count 条文件桥操作" else null
        } catch (error: ApiException) {
            "文件桥待同步：${error.message}"
        }
    }

    private fun enqueue(source: String, op: PendingOp) {
        if (source == "manual") {
            val name = when (op.op) {
                "status" -> "task.update"
                "ignore" -> "ignore.add"
                "unignore" -> "ignore.remove"
                "delete" -> "task.delete"
                else -> return
            }
            val fields = op.status?.let {
                kotlinx.serialization.json.JsonObject(mapOf("status" to kotlinx.serialization.json.JsonPrimitive(it)))
            }
            book.enqueueManual(op.taskId, op.createdAt, name, fields)
            return
        }
        if (PlatformCatalog.get(source) == null) return
        book.enqueue(op.copy(platform = source))
    }

    private fun findTask(id: String): StudyTask? = book.task(id)

    private suspend fun probePc(showChecking: Boolean) {
        val generation = probeGeneration.incrementAndGet()
        val settings = pcSettings()
        val parsed = ServerAddress.normalize(settings.address)
        val address = (parsed as? AddressResult.Ok)?.origin.orEmpty()
        val warning = (parsed as? AddressResult.Ok)?.warning
        fun publish(connection: Connection) {
            update { current ->
                if (generation != probeGeneration.get() || settings != pcSettings()) current
                else current.copy(
                    baseUrl = address,
                    addressWarning = warning,
                    connection = connection,
                    agentTokenSet = settings.token.isNotBlank(),
                    agentToken = settings.token,
                )
            }
        }
        if (settings.address.isBlank()) {
            publish(Connection.LocalOnly)
            return
        }
        if (parsed is AddressResult.Invalid) {
            publish(Connection.Offline(parsed.message))
            return
        }
        if (showChecking) publish(Connection.Checking)
        val connection = try {
            val report = withContext(Dispatchers.IO) {
                InboxRepository(transport) { address }.probe(settings.token)
            }
            Connection.Online(report)
        } catch (error: ApiException) {
            Connection.Offline(error.message ?: "无法连接电脑。手机上的学习任务仍可使用。")
        }
        publish(connection)
    }

    fun reloadLocal() {
        val tasks = book.visibleTasks()
        val ignored = book.ignoredEntries()
        val adapters = PlatformCatalog.ALL.map { spec ->
            PlatformAdapter(
                platform = spec.id,
                label = spec.label,
                loggedIn = sessions.loggedIn(spec.id),
                sync = SyncSnapshot(
                    state = book.meta("sync.${spec.id}.state") ?: "idle",
                    lastAttemptAt = book.meta("sync.${spec.id}.last_attempt"),
                    lastSuccessAt = book.meta("sync.${spec.id}.last_success"),
                    count = book.meta("sync.${spec.id}.count")?.toIntOrNull(),
                    error = book.meta("sync.${spec.id}.error"),
                ),
            )
        }
        update { current ->
            current.copy(
                tasks = tasks,
                tasksPhase = LoadPhase.Ready,
                listError = null,
                adapters = adapters,
                adaptersPhase = LoadPhase.Ready,
                ignored = ignored,
                ignoredPhase = LoadPhase.Ready,
                ignoredError = null,
                localTaskCount = book.taskCount(),
                localRevision = book.revision(),
                pendingOpCount = book.pendingCount(),
                deviceId = deviceId,
                overview = null,
            )
        }
    }

    private fun now(): String = DeviceSyncClock.naive(clockMillis())

    private suspend fun exclusive(block: suspend () -> Unit) {
        exclusive(Unit, block)
    }

    private suspend fun <T> exclusive(fallback: T, block: suspend () -> T): T {
        return SyncGate.mutex.withLock {
            update { it.copy(busy = true) }
            try {
                block()
            } catch (error: CancellationException) {
                throw error
            } catch (error: ApiException) {
                update { it.copy(notice = error.message ?: "请求失败") }
                fallback
            } finally {
                update { it.copy(busy = false, refreshing = false, busyTaskId = null) }
            }
        }
    }

    private fun update(block: (AppState) -> AppState) {
        _state.update { current ->
            val next = block(current)
            next.copy(visible = next.query.select(next.tasks, clockMillis()))
        }
    }
}
