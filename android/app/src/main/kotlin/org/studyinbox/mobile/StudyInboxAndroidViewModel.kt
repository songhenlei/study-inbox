package org.studyinbox.mobile

import android.app.Application
import android.content.Context
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.launch
import org.studyinbox.mobile.core.IgnoredEntry
import org.studyinbox.mobile.core.ServerAddress
import org.studyinbox.mobile.core.StudyInboxModel
import org.studyinbox.mobile.core.AddressResult
import org.studyinbox.mobile.core.InboxRepository
import org.studyinbox.mobile.core.TaskQuery
import org.studyinbox.mobile.net.AndroidHttpTransport

class StudyInboxAndroidViewModel(app: Application) : AndroidViewModel(app) {
    private val prefs = app.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
    private val urls = UrlHolder(prefs.getString(KEY_URL, "").orEmpty())
    val model = StudyInboxModel(InboxRepository(AndroidHttpTransport(), urls::get))

    init {
        viewModelScope.launch { model.bootstrap() }
    }

    fun refreshTasks(fromPull: Boolean = false) = launch { model.refreshTasks(fromPull) }
    fun refreshPlatforms() = launch { model.refreshPlatforms() }
    fun refreshIgnored() = launch { model.refreshIgnored() }
    fun syncAll() = launch { model.syncAll() }
    fun syncPlatform(platform: String) = launch { model.syncPlatform(platform) }
    fun setQuery(query: TaskQuery) = model.setQuery(query)
    fun selectTask(id: String?) = model.selectTask(id)
    fun consumeNotice(shown: String) = model.consumeNotice(shown)
    fun retest() = launch { model.onAddressSaved() }

    fun submitAddress(raw: String) {
        when (val parsed = ServerAddress.normalize(raw)) {
            is AddressResult.Invalid -> model.showNotice(parsed.message)
            is AddressResult.Ok -> {
                urls.set(parsed.origin)
                prefs.edit().putString(KEY_URL, parsed.origin).apply()
                launch { model.onAddressSaved() }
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

    private class UrlHolder(initial: String) {
        @Volatile private var value: String = initial
        fun get(): String = value
        fun set(next: String) { value = next }
    }

    private companion object {
        const val PREFS = "study_inbox"
        const val KEY_URL = "base_url"
    }
}
