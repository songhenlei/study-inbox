package org.studyinbox.mobile.core

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** 与 `core/store.py` 的 tasks 列、`GET /api/tasks` 返回值一致。 */
@Serializable
data class StudyTask(
    val id: String,
    val source: String,
    @SerialName("native_id") val nativeId: String? = null,
    val type: String,
    val title: String,
    val course: String? = null,
    @SerialName("start_at") val startAt: String? = null,
    @SerialName("due_at") val dueAt: String? = null,
    @SerialName("due_date_hint") val dueDateHint: String? = null,
    val status: String,
    val url: String? = null,
    @SerialName("url_kind") val urlKind: String? = null,
    @SerialName("source_state") val sourceState: String? = null,
    @SerialName("last_synced_at") val lastSyncedAt: String? = null,
    @SerialName("confirmed_at") val confirmedAt: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
)

/** `GET /api/adapters` 的一项。`sync` 来自服务端内存里的同步状态。 */
@Serializable
data class PlatformAdapter(
    val platform: String,
    val label: String = "",
    @SerialName("logged_in") val loggedIn: Boolean = false,
    val sync: SyncSnapshot? = null,
)

@Serializable
data class SyncSnapshot(
    val state: String = "idle",
    @SerialName("last_attempt_at") val lastAttemptAt: String? = null,
    @SerialName("last_success_at") val lastSuccessAt: String? = null,
    val count: Int? = null,
    val error: String? = null,
)

@Serializable
data class SyncResult(
    val synced: Int,
    val platform: String = "",
)

@Serializable
data class IgnoredEntry(
    val kind: String,
    val ref: String,
    @SerialName("created_at") val createdAt: String? = null,
    val title: String? = null,
    val course: String? = null,
) {
    fun courseParts(): Pair<String, String>? {
        if (kind != "course") return null
        val split = ref.indexOf('|')
        if (split <= 0 || split >= ref.lastIndex) return null
        return ref.substring(0, split) to ref.substring(split + 1)
    }
}

@Serializable
internal data class IgnoredListBody(val items: List<IgnoredEntry> = emptyList())

@Serializable
internal data class HealthBody(val ok: Boolean = false)

@Serializable
internal data class RevisionBody(
    val rev: Long = 0,
    @SerialName("store_version") val storeVersion: Long = 0,
)

@Serializable
internal data class TaskIdBody(@SerialName("task_id") val taskId: String)

data class ConnectionReport(
    val demo: Boolean,
    val rev: Long?,
    val storeVersion: Long?,
)

data class OverviewStats(
    val grades: Int?,
    val onlineCourses: Int?,
    val timetableEntries: Int?,
)
