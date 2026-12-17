package org.studyinbox.mobile.core.local

import org.studyinbox.mobile.core.StudyTask
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter
import java.time.format.DateTimeParseException

/** 与 `core/store.py` 的合并、测验过滤和清理规则对齐。时间是无时区的北京时间。 */
object TaskRules {
    private val duePattern = Regex(
        """\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})?""",
    )
    private val datePattern = Regex("""\d{4}-\d{2}-\d{2}""")
    private val seconds = DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss")

    private val homeworkKeep = listOf("作业", "实验", "报告", "论文", "设计", "汇报")
    private val chapterQuiz = listOf(
        "章节测验", "章节测试", "章节练习",
        "随堂测验", "随堂测试", "随堂练习",
        "课堂测验", "课堂测试", "课堂练习",
        "单元测验", "单元测试", "小测验", "小测", "自测",
    )
    private val exercise = listOf("练习", "测验", "测试", "习题")
    val quizSources = setOf("chaoxing", "yuketang")

    fun isChapterQuizOrExercise(title: String?): Boolean {
        val text = title?.trim().orEmpty()
        if (text.isEmpty()) return false
        if (homeworkKeep.any { it in text }) return false
        if (chapterQuiz.any { it in text }) return true
        if (exercise.any { it in text }) return true
        return false
    }

    fun prepare(task: StudyTask, now: String): StudyTask {
        val start = normalizeDue(task.startAt)
        val due = normalizeDue(task.dueAt)
        val hint = if (due != null) null else normalizeDateHint(task.dueDateHint)
        val status = task.status.takeIf { it == "todo" || it == "done" || it == "unknown" } ?: "unknown"
        val id = task.id.trim().ifBlank {
            TaskIdentity.makeId(task.source, task.nativeId, task.title, task.course, task.type)
        }
        return task.copy(
            id = id,
            startAt = start,
            dueAt = due,
            dueDateHint = hint,
            status = status,
            createdAt = task.createdAt?.takeIf { it.isNotBlank() } ?: now,
            updatedAt = task.updatedAt?.takeIf { it.isNotBlank() } ?: now,
        )
    }

    /** 已确认的 done 不被后续平台快照改回未完成。 */
    fun merge(previous: StudyTask?, incoming: StudyTask, now: String): StudyTask {
        val prepared = prepare(incoming, now)
        if (previous == null) return prepared
        var status = prepared.status
        var confirmed = prepared.confirmedAt
        if (!previous.confirmedAt.isNullOrBlank() && previous.status == "done") {
            status = "done"
            confirmed = previous.confirmedAt
        }
        return prepared.copy(
            createdAt = previous.createdAt ?: prepared.createdAt,
            updatedAt = now,
            status = status,
            confirmedAt = confirmed,
        )
    }

    fun applyStatus(task: StudyTask, status: String, now: String): StudyTask {
        val confirmed = if (status == "done") task.confirmedAt?.takeIf { it.isNotBlank() } ?: now else null
        return task.copy(status = status, confirmedAt = confirmed, updatedAt = now)
    }

    fun blocked(task: StudyTask, deleted: Set<Pair<String, String>>): Boolean {
        if ("task" to task.id in deleted) return true
        val course = "course" to "${task.source}|${task.course.orEmpty()}"
        return course in deleted
    }

    fun dropQuizHomework(task: StudyTask): Boolean =
        task.type == "homework" && task.source in quizSources && isChapterQuizOrExercise(task.title)

    fun idsToPrune(
        tasks: List<StudyTask>,
        ignoredTasks: Set<String>,
        ignoredCourses: Set<String>,
        now: String,
        examRetentionDays: Int = 7,
    ): Set<String> {
        val remove = mutableSetOf<String>()
        for (task in tasks) {
            if (task.id in ignoredTasks) continue
            if ("${task.source}|${task.course.orEmpty()}" in ignoredCourses) continue
            if (task.status == "done" && task.type in setOf("homework", "notice")) {
                if (task.dueAt == null || task.dueAt < now) remove += task.id
            }
            if (dropQuizHomework(task)) remove += task.id
        }
        val cutoff = parseNaive(now)?.minusDays(examRetentionDays.toLong())
        if (cutoff != null) {
            for (task in tasks) {
                if (task.type != "exam" || task.id in remove) continue
                if (task.id in ignoredTasks) continue
                if ("${task.source}|${task.course.orEmpty()}" in ignoredCourses) continue
                val ended = examEndedAt(task.startAt, task.dueAt) ?: continue
                if (ended < cutoff) remove += task.id
            }
        }
        return remove
    }

    fun examEndedAt(startAt: String?, dueAt: String?): LocalDateTime? {
        val start = parseNaive(startAt)
        val due = parseNaive(dueAt)
        return when {
            start != null && due != null && due > start -> due
            start != null -> start.toLocalDate().plusDays(1).atStartOfDay()
            due != null -> due
            else -> null
        }
    }

    fun normalizeDue(value: String?): String? {
        if (value.isNullOrBlank()) return null
        val text = value.trim()
        if (!duePattern.matches(text)) return null
        return try {
            val iso = text.replace(' ', 'T').replace("Z", "+00:00")
            if (iso.endsWith("Z") || Regex("""[+-]\d{2}:\d{2}$""").containsMatchIn(iso)) {
                val offset = java.time.OffsetDateTime.parse(iso)
                offset.atZoneSameInstant(java.time.ZoneOffset.ofHours(8)).toLocalDateTime().format(seconds)
            } else {
                val local = when {
                    iso.length == 16 -> LocalDateTime.parse(iso, DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm"))
                    else -> LocalDateTime.parse(iso)
                }
                local.withNano(0).format(seconds)
            }
        } catch (error: DateTimeParseException) {
            null
        }
    }

    fun normalizeDateHint(value: String?): String? {
        if (value.isNullOrBlank()) return null
        val text = value.trim()
        if (!datePattern.matches(text)) return null
        return try {
            LocalDate.parse(text).toString()
        } catch (error: DateTimeParseException) {
            null
        }
    }

    fun parseNaive(value: String?): LocalDateTime? {
        if (value.isNullOrBlank()) return null
        val text = value.trim().replace(' ', 'T').removeSuffix("Z")
        return try {
            when {
                text.length == 16 -> LocalDateTime.parse(text, DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm"))
                else -> LocalDateTime.parse(text.take(19))
            }
        } catch (error: DateTimeParseException) {
            null
        }
    }
}
