package org.studyinbox.mobile.core

import java.time.Instant
import java.time.OffsetDateTime
import java.time.ZoneOffset
import java.time.format.DateTimeParseException
import java.time.temporal.ChronoUnit

/** 与网页 `timestamp()` 一致：没有时区的时间按北京时间理解。 */
object BeijingTime {
    val ZONE: ZoneOffset = ZoneOffset.ofHours(8)
    const val DAY: Long = 24L * 60 * 60 * 1000
    const val HOUR: Long = 60L * 60 * 1000

    private val zoned = Regex("""(?:Z|[+-]\d{2}:\d{2})$""", RegexOption.IGNORE_CASE)

    fun parse(value: String?): Long? {
        if (value.isNullOrBlank()) return null
        val iso = value.trim().replace(' ', 'T')
        val withZone = if (zoned.containsMatchIn(iso)) iso else iso + "+08:00"
        return try {
            OffsetDateTime.parse(withZone).toInstant().toEpochMilli()
        } catch (error: DateTimeParseException) {
            null
        }
    }

    /** 网页 `getBounds().later`：北京时间下一个零点再加 7 天。 */
    fun laterBound(now: Long): Long {
        val tomorrow = Instant.ofEpochMilli(now).atOffset(ZONE).toLocalDate().plusDays(1)
        return tomorrow.atStartOfDay().toInstant(ZONE).toEpochMilli() + 7 * DAY
    }

    fun isExpiredHomework(task: StudyTask, now: Long): Boolean {
        if (task.type == "exam") return false
        val due = parse(task.dueAt) ?: return false
        return due < now
    }

    fun calendarDays(from: Long, to: Long): Long {
        val start = Instant.ofEpochMilli(from).atOffset(ZONE).toLocalDate()
        val end = Instant.ofEpochMilli(to).atOffset(ZONE).toLocalDate()
        return ChronoUnit.DAYS.between(start, end)
    }
}
