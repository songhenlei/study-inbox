package org.studyinbox.mobile

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import android.net.Uri
import android.provider.OpenableColumns
import java.io.ByteArrayOutputStream
import org.studyinbox.mobile.core.ApiErrorKind
import org.studyinbox.mobile.core.ApiException
import org.studyinbox.mobile.core.PC_ADDRESS_REQUIRED
import org.studyinbox.mobile.core.TIMETABLE_PDF_LIMIT
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.studyinbox.mobile.core.DeviceOverview
import org.studyinbox.mobile.core.DeviceOverviewClient
import org.studyinbox.mobile.core.local.AgentFileBridge
import org.studyinbox.mobile.core.sync.DeviceSyncClock
import org.studyinbox.mobile.core.sync.SyncGate
import org.studyinbox.mobile.data.BridgeFolder
import org.studyinbox.mobile.data.PcOverviewCache
import org.studyinbox.mobile.net.AndroidHttpTransport
import org.studyinbox.mobile.core.AddressResult
import org.studyinbox.mobile.core.IgnoredEntry
import org.studyinbox.mobile.core.ServerAddress
import org.studyinbox.mobile.core.TaskQuery
import org.studyinbox.mobile.sync.PhoneRuntime

data class PcOverviewState(
    val origin: String = "",
    val snapshot: DeviceOverview? = null,
    val loading: Boolean = false,
    val online: Boolean = false,
    val error: String? = null,
)

data class BridgeUiState(val folder: Uri?, val lastResult: String?, val busy: Boolean = false, val message: String? = null)

class StudyInboxAndroidViewModel(app: Application) : AndroidViewModel(app) {
    private val runtime = PhoneRuntime(app)
    val model = runtime.model
    private val cache = PcOverviewCache(app)
    private val pcTransport = AndroidHttpTransport()
    private val folder = BridgeFolder(app)
    private val bridge = AgentFileBridge(runtime.book)
    private val _overview = MutableStateFlow(PcOverviewState())
    val overview = _overview.asStateFlow()
    private val _bridgeUi = MutableStateFlow(BridgeUiState(folder.folder, folder.lastResult))
    val bridgeUi = _bridgeUi.asStateFlow()
    private var calendarFile: String? = null
    private var calendarBusy = false

    fun refreshOverview() = overviewAction()

    fun overviewAction(write: (DeviceOverviewClient.() -> Unit)? = null, complete: (Boolean) -> Unit = {}) {
        val connection = model.state.value
        val address = connection.baseUrl
        val current = _overview.value
        if (current.loading) return
        _overview.value = (if (current.origin == address) current else PcOverviewState(origin = address))
            .copy(loading = true, error = null)
        launch {
            val cached = withContext(Dispatchers.IO) { cache.read(address) }
            if (_overview.value.snapshot == null) _overview.value = _overview.value.copy(snapshot = cached)
            val client = DeviceOverviewClient(pcTransport, address, connection.agentToken)
            var written = false
            try {
                val fresh = withContext(Dispatchers.IO) {
                    if (write != null) {
                        client.write()
                        written = true
                    }
                    client.refresh(now()) { cache.save(address, it) }
                }
                _overview.value = PcOverviewState(address, fresh, online = true)
                complete(true)
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                val message = error.message ?: "无法刷新数据"
                val rejectedWrite = write != null && !written && error is ApiException &&
                    error.kind != ApiErrorKind.NETWORK
                _overview.value = _overview.value.copy(
                    loading = false,
                    online = rejectedWrite && _overview.value.online,
                    error = if (written) "电脑已保存，刷新失败：$message" else message,
                )
                complete(written)
            }
            val latest = model.state.value
            if (latest.baseUrl != address || latest.agentToken != connection.agentToken) refreshOverview()
        }
    }

    fun importTimetable(uri: Uri) {
        if (model.state.value.baseUrl.isBlank()) {
            model.showNotice(PC_ADDRESS_REQUIRED)
            return
        }
        var imported: Int? = null
        overviewAction(write = {
            val (name, bytes) = readTimetablePdf(uri)
            imported = importTimetable(name, bytes)
        }) { saved ->
            val message = if (saved) "已导入 $imported 条课程" else null
            model.showNotice(listOfNotNull(message, _overview.value.error).joinToString("\n"))
        }
    }

    private fun readTimetablePdf(uri: Uri): Pair<String, ByteArray> {
        val resolver = getApplication<Application>().contentResolver
        val name = runCatching {
            resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
                if (it.moveToFirst()) it.getString(0) else null
            }
        }.getOrNull()?.takeIf { it.isNotBlank() } ?: "日程表.pdf"
        val bytes = try {
            checkNotNull(resolver.openInputStream(uri)).use { input ->
                val out = ByteArrayOutputStream()
                val buffer = ByteArray(8192)
                while (true) {
                    val count = input.read(buffer)
                    if (count < 0) break
                    if (out.size() + count > TIMETABLE_PDF_LIMIT) {
                        throw ApiException(ApiErrorKind.CONFIG, "PDF 不能超过 10 MB")
                    }
                    out.write(buffer, 0, count)
                }
                out.toByteArray()
            }
        } catch (error: ApiException) {
            throw error
        } catch (error: Exception) {
            throw ApiException(ApiErrorKind.CONFIG, "无法读取所选 PDF，请重新选择文件", cause = error)
        }
        return name to bytes
    }

    fun fetchCalendar(ready: (Boolean) -> Unit) = launch {
        if (calendarBusy) return@launch
        calendarBusy = true
        val connection = model.state.value
        val result = try {
            withContext(Dispatchers.IO) {
                DeviceOverviewClient(pcTransport, connection.baseUrl, connection.agentToken).export()
            }
        } catch (error: CancellationException) {
            throw error
        } catch (_: Exception) {
            null
        }
        calendarFile = result
        if (result == null) calendarBusy = false
        ready(result != null)
    }

    fun saveCalendar(uri: Uri?, finished: (Boolean) -> Unit) = launch {
        val content = calendarFile
        calendarFile = null
        calendarBusy = false
        if (uri == null) return@launch
        val success = withContext(Dispatchers.IO) {
            content != null && runCatching {
                checkNotNull(getApplication<Application>().contentResolver.openOutputStream(uri, "wt")).use {
                    it.write(content.toByteArray(Charsets.UTF_8))
                }
            }.isSuccess
        }
        finished(success)
    }

    fun selectBridgeFolder(uri: Uri) = bridgeAction {
        folder.select(uri)
        "已选择共享文件夹"
    }

    fun exportBridge() = bridgeAction {
        val address = model.state.value.baseUrl
        val schedule = cache.read(address)?.schedule.orEmpty()
        folder.write("study-inbox-state.json", bridge.state(now(), schedule))
        "已写入 study-inbox-state.json"
    }

    fun writeBridgeReadme() = bridgeAction {
        folder.write("README.txt", BridgeFolder.README)
        "已写入 README.txt"
    }

    fun runBridgeOps() = bridgeAction {
        val stamp = now()
        val result = try {
            val input = folder.readOps()
            SyncGate.mutex.withLock { bridge.execute(input, stamp) }
        } catch (error: CancellationException) {
            throw error
        } catch (error: Exception) {
            bridge.failure(error.message ?: "无法读取操作文件", stamp)
        }
        val json = result.json()
        folder.recordResult(json)
        folder.write("study-inbox-result.json", json)
        when {
            !result.ok -> "操作失败，已保留原有数据"
            result.dryRun -> "预检通过，未写入本地库"
            else -> "已提交 ${result.applied} 条操作"
        }
    }

    private fun bridgeAction(action: suspend () -> String) {
        if (_bridgeUi.value.busy) return
        _bridgeUi.value = _bridgeUi.value.copy(busy = true, message = null)
        launch {
            val message = try {
                withContext(Dispatchers.IO) { action() }
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                error.message ?: "共享目录读写失败"
            }
            _bridgeUi.value = BridgeUiState(folder.folder, folder.lastResult, message = message)
            model.reloadLocal()
        }
    }

    private fun now() = DeviceSyncClock.naive(System.currentTimeMillis())

    init {
        viewModelScope.launch { model.bootstrap() }
    }

    fun refreshTasks(fromPull: Boolean = false) = launch { model.refreshTasks(fromPull) }
    fun refreshPlatforms() = model.refreshPlatforms()
    fun refreshIgnored() = model.refreshIgnored()
    fun syncAll() = launch {
        model.syncAll()
        if (model.state.value.baseUrl.isNotBlank()) refreshOverview()
    }
    fun syncPlatform(platform: String) = launch { model.syncPlatform(platform) }
    fun setQuery(query: TaskQuery) = model.setQuery(query)
    fun selectTask(id: String?) = model.selectTask(id)
    fun consumeNotice(shown: String) = model.consumeNotice(shown)
    fun reloadLocal() = model.reloadLocal()
    fun retest() = launch { model.onPcChanged() }

    fun onLoginFinished(platform: String) {
        model.onLoginFinished(platform)
        syncPlatform(platform)
    }

    fun clearLogin(platform: String) {
        runtime.clearPlatformCookies(platform)
        model.clearLogin(platform)
    }

    fun submitPc(rawUrl: String, token: String) {
        runtime.saveToken(token.trim())
        if (rawUrl.isBlank()) {
            runtime.clearUrl()
            launch { model.onPcChanged() }
            return
        }
        when (val parsed = ServerAddress.normalize(rawUrl)) {
            is AddressResult.Invalid -> model.showNotice(parsed.message)
            is AddressResult.Ok -> {
                runtime.saveUrl(parsed.origin)
                launch { model.onPcChanged() }
            }
        }
    }

    fun setStatus(id: String, status: String, onFinished: (Boolean) -> Unit = {}) {
        launch { onFinished(model.setStatus(id, status)) }
    }

    fun ignoreTask(id: String, onFinished: (Boolean) -> Unit = {}) {
        launch { onFinished(model.ignoreTask(id)) }
    }

    fun deleteTask(id: String, onFinished: (Boolean) -> Unit = {}) {
        launch { onFinished(model.deleteTask(id)) }
    }

    fun restore(entry: IgnoredEntry) = launch { model.restore(entry) }

    private fun launch(block: suspend () -> Unit) {
        viewModelScope.launch { block() }
    }
}
