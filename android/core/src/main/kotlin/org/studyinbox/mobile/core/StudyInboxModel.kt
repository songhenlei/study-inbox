package org.studyinbox.mobile.core

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlin.coroutines.cancellation.CancellationException

sealed class Connection {
    data object NeedsSetup : Connection()
    /** 没有配置电脑地址。收件箱只读手机本地库。 */
    data object LocalOnly : Connection()
    data object Checking : Connection()
    data class Online(val report: ConnectionReport) : Connection()
    data class Offline(val message: String) : Connection()
}

enum class LoadPhase { Idle, Loading, Ready, Failed }

data class SyncProgress(
    val running: Boolean,
    val headline: String,
    val lines: List<String>,
)

data class AppState(
    val baseUrl: String = "",
    val addressWarning: String? = null,
    val connection: Connection = Connection.NeedsSetup,
    val tasksPhase: LoadPhase = LoadPhase.Idle,
    val tasks: List<StudyTask> = emptyList(),
    val visible: List<StudyTask> = emptyList(),
    val query: TaskQuery = TaskQuery(),
    val refreshing: Boolean = false,
    val adaptersPhase: LoadPhase = LoadPhase.Idle,
    val adapters: List<PlatformAdapter> = emptyList(),
    val overview: OverviewStats? = null,
    val ignoredPhase: LoadPhase = LoadPhase.Idle,
    val ignored: List<IgnoredEntry> = emptyList(),
    val sync: SyncProgress? = null,
    val notice: String? = null,
    val listError: String? = null,
    val ignoredError: String? = null,
    val busy: Boolean = false,
    val busyTaskId: String? = null,
    val selectedId: String? = null,
    val agentTokenSet: Boolean = false,
    val agentToken: String = "",
    val localTaskCount: Int = 0,
    val localRevision: Long = 0,
    val pendingOpCount: Int = 0,
    val deviceId: String = "",
) {
    val selected: StudyTask? get() = tasks.firstOrNull { it.id == selectedId }
    val online: Boolean get() = connection is Connection.Online
}

class StudyInboxModel(
    private val repository: InboxRepository,
    private val clock: () -> Long = { System.currentTimeMillis() },
) {
    private val op = Mutex()
    private val _state = MutableStateFlow(AppState())
    val state: StateFlow<AppState> = _state.asStateFlow()

    suspend fun bootstrap() {
        exclusive { connectCurrent() }
    }

    suspend fun onAddressSaved() {
        exclusive {
            _state.update { it.copy(tasks = emptyList(), visible = emptyList(), sync = null) }
            connectCurrent()
        }
    }

    fun setQuery(query: TaskQuery) = update { it.copy(query = query) }

    fun selectTask(id: String?) = update { it.copy(selectedId = id) }

    fun showNotice(message: String) = update { it.copy(notice = message) }

    fun consumeNotice(shown: String) = update { current ->
        if (current.notice == shown) current.copy(notice = null) else current
    }

    suspend fun refreshTasks(fromPull: Boolean = false) {
        exclusive { loadTasks(fromPull) }
    }

    suspend fun refreshPlatforms() {
        exclusive { loadPlatforms() }
    }

    suspend fun refreshIgnored() {
        exclusive { loadIgnored() }
    }

    suspend fun setStatus(id: String, status: String): Boolean = exclusiveResult(false) {
        update { it.copy(busyTaskId = id) }
        try {
            val saved = withContext(Dispatchers.IO) { repository.patchStatus(id, status) }
            update { current ->
                current.copy(
                    tasks = current.tasks.map { task -> if (task.id == saved.id) saved else task },
                    notice = if (status == "done") "已标记完成" else "已标为未完成",
                )
            }
            val fresh = withContext(Dispatchers.IO) { runCatching { repository.tasks() }.getOrNull() }
            if (fresh != null) update { it.copy(tasks = fresh, tasksPhase = LoadPhase.Ready) }
            true
        } catch (error: ApiException) {
            update { it.copy(notice = error.message) }
            false
        }
    }

    suspend fun ignoreTask(id: String): Boolean = exclusiveResult(false) {
        update { it.copy(busyTaskId = id) }
        try {
            withContext(Dispatchers.IO) { repository.ignoreTask(id) }
            update { current ->
                current.copy(
                    tasks = current.tasks.filterNot { it.id == id },
                    selectedId = null,
                    notice = "已忽略，可在「已忽略」中恢复",
                )
            }
            val fresh = withContext(Dispatchers.IO) { runCatching { repository.tasks() }.getOrNull() }
            if (fresh != null) update { it.copy(tasks = fresh, tasksPhase = LoadPhase.Ready) }
            true
        } catch (error: ApiException) {
            update { it.copy(notice = error.message) }
            false
        }
    }

    suspend fun deleteTask(id: String): Boolean = exclusiveResult(false) {
        update { it.copy(busyTaskId = id) }
        try {
            withContext(Dispatchers.IO) { repository.deleteTask(id) }
            update { current ->
                current.copy(
                    tasks = current.tasks.filterNot { it.id == id },
                    selectedId = null,
                    notice = "已彻底删除",
                )
            }
            true
        } catch (error: ApiException) {
            update { it.copy(notice = error.message) }
            false
        }
    }

    suspend fun restore(entry: IgnoredEntry): Boolean = exclusiveResult(false) {
        try {
            withContext(Dispatchers.IO) { repository.restore(entry) }
            update { current ->
                current.copy(
                    ignored = current.ignored.filterNot { it.kind == entry.kind && it.ref == entry.ref },
                    notice = "已恢复",
                )
            }
            val tasks = withContext(Dispatchers.IO) { runCatching { repository.tasks() }.getOrNull() }
            val ignored = withContext(Dispatchers.IO) { runCatching { repository.ignored() }.getOrNull() }
            update { current ->
                current.copy(
                    tasks = tasks ?: current.tasks,
                    tasksPhase = if (tasks != null) LoadPhase.Ready else current.tasksPhase,
                    ignored = ignored ?: current.ignored,
                    ignoredPhase = if (ignored != null) LoadPhase.Ready else current.ignoredPhase,
                )
            }
            true
        } catch (error: ApiException) {
            update { it.copy(notice = error.message) }
            false
        }
    }

    suspend fun syncAll() {
        exclusive {
            val adapters = loadAdapterSnapshot() ?: return@exclusive
            val targets = adapters.filter { it.loggedIn }
            if (targets.isEmpty()) {
                update {
                    it.copy(
                        sync = SyncProgress(false, "没有已登录的平台", listOf("请先在电脑上登录学习平台，登录成功后再同步。")),
                    )
                }
                return@exclusive
            }
            val lines = mutableListOf<String>()
            targets.forEachIndexed { index, item ->
                val name = item.label.ifBlank { sourceLabel(item.platform) }
                update { it.copy(sync = SyncProgress(true, "正在同步 $name（${index + 1}/${targets.size}）", lines.toList())) }
                lines += syncOne(item.platform, name)
                update { it.copy(sync = SyncProgress(true, "正在同步", lines.toList())) }
            }
            update { it.copy(sync = SyncProgress(false, "同步结束", lines.toList())) }
            reloadAfterSync()
        }
    }

    suspend fun syncPlatform(platform: String) {
        exclusive {
            val known = _state.value.adapters.firstOrNull { it.platform == platform }
            val name = known?.label?.ifBlank { null } ?: sourceLabel(platform)
            update { it.copy(sync = SyncProgress(true, "正在同步 $name", emptyList())) }
            val line = syncOne(platform, name)
            update { it.copy(sync = SyncProgress(false, "同步结束", listOf(line))) }
            reloadAfterSync()
        }
    }

    private suspend fun connectCurrent() {
        val raw = repository.configuredRaw()
        if (raw.isEmpty()) {
            update {
                it.copy(
                    baseUrl = "",
                    addressWarning = null,
                    connection = Connection.NeedsSetup,
                    tasksPhase = LoadPhase.Idle,
                )
            }
            return
        }
        when (val parsed = ServerAddress.normalize(raw)) {
            is AddressResult.Invalid -> update {
                it.copy(baseUrl = "", addressWarning = null, connection = Connection.Offline(parsed.message), tasksPhase = LoadPhase.Failed)
            }
            is AddressResult.Ok -> {
                update {
                    it.copy(
                        baseUrl = parsed.origin,
                        addressWarning = parsed.warning,
                        connection = Connection.Checking,
                        tasksPhase = LoadPhase.Loading,
                    )
                }
                try {
                    val report = withContext(Dispatchers.IO) { repository.probe() }
                    update { it.copy(connection = Connection.Online(report)) }
                } catch (error: ApiException) {
                    update {
                        it.copy(
                            connection = Connection.Offline(error.message ?: "无法连接"),
                            tasksPhase = LoadPhase.Failed,
                        )
                    }
                    return
                }
                loadTasks(fromPull = false)
                loadPlatformsQuietly()
            }
        }
    }

    private suspend fun loadTasks(fromPull: Boolean) {
        update { current ->
            current.copy(
                refreshing = fromPull,
                tasksPhase = if (current.tasks.isEmpty()) LoadPhase.Loading else current.tasksPhase,
            )
        }
        try {
            val tasks = withContext(Dispatchers.IO) { repository.tasks() }
            update { it.copy(tasks = tasks, tasksPhase = LoadPhase.Ready, listError = null) }
        } catch (error: ApiException) {
            val message = error.message ?: "读取收件箱失败"
            update { current ->
                val offline = error.kind == ApiErrorKind.NETWORK || error.kind == ApiErrorKind.CONFIG
                current.copy(
                    tasksPhase = if (current.tasks.isEmpty()) LoadPhase.Failed else LoadPhase.Ready,
                    listError = if (current.tasks.isEmpty()) message else null,
                    notice = if (current.tasks.isEmpty()) null else message,
                    connection = if (offline) Connection.Offline(message) else current.connection,
                )
            }
        }
    }

    private suspend fun loadPlatforms() {
        if (repository.configuredRaw().isEmpty()) {
            update { it.copy(adaptersPhase = LoadPhase.Failed, notice = "请先在设置中填写电脑上的服务地址") }
            return
        }
        update { current ->
            current.copy(adaptersPhase = if (current.adapters.isEmpty()) LoadPhase.Loading else current.adaptersPhase)
        }
        try {
            val adapters = withContext(Dispatchers.IO) { repository.adapters() }
            val overview = withContext(Dispatchers.IO) { repository.overview() }
            update { it.copy(adapters = adapters, overview = overview, adaptersPhase = LoadPhase.Ready) }
        } catch (error: ApiException) {
            update { current ->
                current.copy(
                    adaptersPhase = if (current.adapters.isEmpty()) LoadPhase.Failed else LoadPhase.Ready,
                    notice = error.message,
                )
            }
        }
    }

    private suspend fun loadPlatformsQuietly() {
        val adapters = withContext(Dispatchers.IO) { runCatching { repository.adapters() }.getOrNull() } ?: return
        val overview = withContext(Dispatchers.IO) { runCatching { repository.overview() }.getOrNull() }
        update {
            it.copy(
                adapters = adapters,
                overview = overview ?: it.overview,
                adaptersPhase = LoadPhase.Ready,
            )
        }
    }

    private suspend fun loadIgnored() {
        if (repository.configuredRaw().isEmpty()) {
            update { it.copy(ignoredPhase = LoadPhase.Failed, notice = "请先在设置中填写电脑上的服务地址") }
            return
        }
        update { current ->
            current.copy(ignoredPhase = if (current.ignored.isEmpty()) LoadPhase.Loading else current.ignoredPhase)
        }
        try {
            val items = withContext(Dispatchers.IO) { repository.ignored() }
            update { it.copy(ignored = items, ignoredPhase = LoadPhase.Ready, ignoredError = null) }
        } catch (error: ApiException) {
            val message = error.message ?: "读取已忽略列表失败"
            update { current ->
                current.copy(
                    ignoredPhase = if (current.ignored.isEmpty()) LoadPhase.Failed else LoadPhase.Ready,
                    ignoredError = if (current.ignored.isEmpty()) message else null,
                    notice = if (current.ignored.isEmpty()) null else message,
                )
            }
        }
    }

    private suspend fun loadAdapterSnapshot(): List<PlatformAdapter>? = try {
        val adapters = withContext(Dispatchers.IO) { repository.adapters() }
        update { it.copy(adapters = adapters, adaptersPhase = LoadPhase.Ready) }
        adapters
    } catch (error: ApiException) {
        update { it.copy(notice = error.message, sync = SyncProgress(false, "无法读取平台状态", listOf(error.message ?: "请求失败"))) }
        null
    }

    private suspend fun syncOne(platform: String, name: String): String = try {
        val result = withContext(Dispatchers.IO) { repository.sync(platform) }
        "$name：本次读到 ${result.synced} 条"
    } catch (error: ApiException) {
        "$name：${error.message ?: "同步失败"}"
    }

    private suspend fun reloadAfterSync() {
        val tasks = withContext(Dispatchers.IO) { runCatching { repository.tasks() }.getOrNull() }
        val adapters = withContext(Dispatchers.IO) { runCatching { repository.adapters() }.getOrNull() }
        val overview = withContext(Dispatchers.IO) { runCatching { repository.overview() }.getOrNull() }
        update { current ->
            current.copy(
                tasks = tasks ?: current.tasks,
                tasksPhase = if (tasks != null) LoadPhase.Ready else current.tasksPhase,
                adapters = adapters ?: current.adapters,
                adaptersPhase = if (adapters != null) LoadPhase.Ready else current.adaptersPhase,
                overview = overview ?: current.overview,
                connection = if (tasks != null && current.connection is Connection.Offline) {
                    Connection.Online(ConnectionReport(demo = false, rev = null, storeVersion = null))
                } else {
                    current.connection
                },
            )
        }
    }

    private suspend fun exclusive(block: suspend () -> Unit) {
        exclusiveResult(Unit, block)
    }

    private suspend fun <T> exclusiveResult(fallback: T, block: suspend () -> T): T {
        return op.withLock {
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
            next.copy(visible = next.query.select(next.tasks, clock()))
        }
    }
}
