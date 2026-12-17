package org.studyinbox.mobile

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.launch
import org.studyinbox.mobile.core.AddressResult
import org.studyinbox.mobile.core.IgnoredEntry
import org.studyinbox.mobile.core.ServerAddress
import org.studyinbox.mobile.core.TaskQuery
import org.studyinbox.mobile.sync.PhoneRuntime

class StudyInboxAndroidViewModel(app: Application) : AndroidViewModel(app) {
    private val runtime = PhoneRuntime(app)
    val model = runtime.model

    init {
        viewModelScope.launch { model.bootstrap() }
    }

    fun refreshTasks(fromPull: Boolean = false) = launch { model.refreshTasks(fromPull) }
    fun refreshPlatforms() = model.refreshPlatforms()
    fun refreshIgnored() = model.refreshIgnored()
    fun syncAll() = launch { model.syncAll() }
    fun syncPlatform(platform: String) = launch { model.syncPlatform(platform) }
    fun setQuery(query: TaskQuery) = model.setQuery(query)
    fun selectTask(id: String?) = model.selectTask(id)
    fun consumeNotice(shown: String) = model.consumeNotice(shown)
    fun reloadLocal() = model.reloadLocal()
    fun retest() = launch { model.onPcChanged() }

    fun onLoginFinished(platform: String) {
        model.onLoginFinished(platform)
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
