package org.studyinbox.mobile.core

enum class StatusFilter { ALL, UNFINISHED, DONE, UNKNOWN, WITHIN_WEEK }

enum class TypeFilter { ALL, HOMEWORK, EXAM, NOTICE, COURSE }

data class TaskQuery(
    val status: StatusFilter = StatusFilter.UNFINISHED,
    val type: TypeFilter = TypeFilter.ALL,
    val source: String? = null,
    val showExpired: Boolean = false,
) {
    fun select(tasks: List<StudyTask>, now: Long): List<StudyTask> {
        val later = BeijingTime.laterBound(now)
        return tasks.filter { task ->
            val expired = BeijingTime.isExpiredHomework(task, now)
            if (expired && !showExpired) return@filter false
            if (type != TypeFilter.ALL && task.type != type.wire) return@filter false
            if (source != null && task.source != source) return@filter false
            when (status) {
                StatusFilter.ALL -> true
                StatusFilter.UNFINISHED -> task.status != "done"
                StatusFilter.DONE -> task.status == "done"
                StatusFilter.UNKNOWN -> task.status == "unknown"
                StatusFilter.WITHIN_WEEK -> {
                    val due = BeijingTime.parse(task.dueAt) ?: return@filter false
                    task.status != "done" && due < later
                }
            }
        }
    }
}

val TypeFilter.wire: String
    get() = when (this) {
        TypeFilter.HOMEWORK -> "homework"
        TypeFilter.EXAM -> "exam"
        TypeFilter.NOTICE -> "notice"
        TypeFilter.COURSE -> "course"
        TypeFilter.ALL -> ""
    }

val SOURCE_ORDER = listOf("chaoxing", "yiban", "yuketang", "jw", "mooc", "manual")

fun sourcesIn(tasks: List<StudyTask>): List<String> {
    val present = tasks.map { it.source }.toSet()
    val known = SOURCE_ORDER.filter { it in present }
    val extra = present.filter { it !in SOURCE_ORDER }.sorted()
    return known + extra
}
