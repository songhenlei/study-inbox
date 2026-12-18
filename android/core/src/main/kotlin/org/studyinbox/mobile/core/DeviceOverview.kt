package org.studyinbox.mobile.core

import kotlinx.serialization.json.*
import org.studyinbox.mobile.core.local.TaskRules
import java.net.URLEncoder
import java.util.UUID
import java.time.DayOfWeek
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.temporal.ChronoUnit
import java.time.temporal.TemporalAdjusters

fun JsonObject.text(key: String): String? =
    (get(key) as? JsonPrimitive)?.contentOrNull?.takeIf { it.isNotBlank() }

fun JsonObject.obj(key: String): JsonObject? = get(key) as? JsonObject
fun JsonObject.rows(key: String): List<JsonObject> = (get(key) as? JsonArray).orEmpty().filterIsInstance<JsonObject>()
fun JsonObject.flag(key: String): Boolean = get(key) == JsonPrimitive(true)

data class DeviceOverview(val payload: JsonObject, val fetchedAt: String) {
    val schedule get() = payload.rows("schedule")

    companion object {
        fun decode(body: String, fetchedAt: String): DeviceOverview {
            val data = runCatching { apiJson.parseToJsonElement(body) as? JsonObject }.getOrNull()
            if (data == null || !data.flag("ok") ||
                (data["revision"] as? JsonPrimitive)?.longOrNull == null ||
                data.text("generated_at") == null ||
                listOf("term", "academic_summary", "innovation_credits", "online_courses").any { data.obj(it) == null } ||
                listOf("timetable", "schedule", "exams", "grades").any { key ->
                    val array = data[key] as? JsonArray
                    array == null || array.any { it !is JsonObject }
                }
            ) throw ApiException(ApiErrorKind.PARSE, "电脑返回的数据格式不正确")
            return DeviceOverview(data, fetchedAt)
        }
    }
}

fun pcTokenHeaders(token: String): Map<String, String> = token.trim().takeIf { it.isNotEmpty() }?.let {
    mapOf("X-Study-Inbox-Agent-Token" to it, "Authorization" to "Bearer $it")
}.orEmpty()

const val PC_ADDRESS_REQUIRED = "请先在设置 → 连接电脑填写电脑地址"
const val TIMETABLE_PDF_LIMIT = 10 * 1024 * 1024
private const val TIMETABLE_IMPORT = "/api/timetable/import"

class DeviceOverviewClient(
    private val transport: HttpTransport,
    private val origin: String,
    private val token: String,
) {
    fun refresh(now: String, save: (DeviceOverview) -> Unit): DeviceOverview =
        DeviceOverview.decode(request("GET", "/api/device/overview"), now).also(save)

    fun grade(course: String, restore: Boolean) {
        if (restore) {
            val name = URLEncoder.encode(course, "UTF-8")
            request("DELETE", "/api/ignore?kind=score&source=jw&course=$name")
        } else {
            request("POST", "/api/ignore", buildJsonObject {
                put("kind", "score")
                put("source", "jw")
                put("course", course)
            }.toString())
        }
    }

    fun saveSchedule(id: Int?, fields: JsonObject) {
        if (id == null) request("POST", "/api/schedule", fields.toString())
        else request("PATCH", "/api/schedule/$id", fields.toString())
    }

    fun deleteSchedule(id: Int) {
        request("DELETE", "/api/schedule/$id")
    }

    fun importTimetable(filename: String, pdf: ByteArray): Int {
        if (pdf.size > TIMETABLE_PDF_LIMIT) throw ApiException(ApiErrorKind.CONFIG, "PDF 不能超过 10 MB")
        val magic = "%PDF-".toByteArray()
        if (pdf.size < magic.size || !magic.indices.all { pdf[it] == magic[it] }) {
            throw ApiException(ApiErrorKind.CONFIG, "请选择教务 PDF 文件")
        }
        val boundary = "StudyInbox-" + UUID.randomUUID()
        val name = filename.replace("\r", "%0D").replace("\n", "%0A").replace("\"", "%22").replace("\\", "%5C")
        val prefix = ("--$boundary\r\n" +
            "Content-Disposition: form-data; name=\"file\"; filename=\"$name\"\r\n" +
            "Content-Type: application/pdf\r\n\r\n").toByteArray()
        val suffix = "\r\n--$boundary--\r\n".toByteArray()
        // Both desktop implementations cap the whole multipart request.
        val bodySize = prefix.size + pdf.size + suffix.size
        if (bodySize > TIMETABLE_PDF_LIMIT) {
            throw ApiException(ApiErrorKind.CONFIG, "加上上传信息后超过 10 MB，请选择更小的 PDF")
        }
        val body = ByteArray(bodySize)
        prefix.copyInto(body)
        pdf.copyInto(body, prefix.size)
        suffix.copyInto(body, prefix.size + pdf.size)
        val response = request("POST", TIMETABLE_IMPORT,
            headers = mapOf("Content-Type" to "multipart/form-data; boundary=$boundary"),
            binaryBody = body)
        val result = runCatching { apiJson.parseToJsonElement(response) as? JsonObject }.getOrNull()
        return (result?.get("count") as? JsonPrimitive)?.intOrNull?.takeIf { it >= 0 }
            ?: throw ApiException(ApiErrorKind.PARSE, "电脑返回的导入数量格式不正确")
    }

    fun export(): String = request("GET", "/api/export/schedule.ics", headers = mapOf("Accept" to "text/calendar"))
        .also {
            if (!it.startsWith("BEGIN:VCALENDAR")) throw ApiException(ApiErrorKind.PARSE, "电脑返回的日历文件格式不正确")
        }

    private fun request(
        method: String,
        path: String,
        body: String? = null,
        headers: Map<String, String> = emptyMap(),
        binaryBody: ByteArray? = null,
    ): String {
        val address = when (val parsed = ServerAddress.normalize(origin)) {
            is AddressResult.Ok -> parsed.origin
            is AddressResult.Invalid -> throw ApiException(ApiErrorKind.CONFIG, PC_ADDRESS_REQUIRED)
        }
        val response = try {
            transport.execute(HttpRequest(method, address + path, body, headers = pcTokenHeaders(token) + headers,
                retryConnectionFailure = method == "GET", binaryBody = binaryBody,
                timeoutMs = if (path == TIMETABLE_IMPORT) 60_000 else 12_000))
        } catch (error: TransportException) {
            val message = if (path == TIMETABLE_IMPORT) "连不上电脑，请检查同一 Wi-Fi / Tailscale"
                else "电脑暂时连不上，请检查连接后重试"
            throw ApiException(ApiErrorKind.NETWORK, message, cause = error)
        }
        if (response.status !in 200..299) {
            val detail = if (path == TIMETABLE_IMPORT) {
                runCatching { (apiJson.parseToJsonElement(response.body) as? JsonObject)?.text("detail") }.getOrNull()
            } else null
            val message = when {
                detail != null && response.status in setOf(404, 413, 422, 503) &&
                    detail.any { it in '\u4e00'..'\u9fff' } -> detail
                response.status == 404 && path == TIMETABLE_IMPORT -> "电脑端版本太旧，请更新电脑端"
                response.status == 413 && path == TIMETABLE_IMPORT -> "PDF 太大，请选择小于 10 MB 的文件"
                response.status == 422 && path == TIMETABLE_IMPORT -> "无法识别日程，请选择教务 PDF 文件"
                response.status == 503 && path == TIMETABLE_IMPORT -> "电脑暂时无法导入日程，请稍后重试"
                response.status == 404 && path == "/api/device/overview" -> "电脑端版本太旧，请更新电脑端"
                response.status == 401 && token.isBlank() -> "请在设置 → 连接电脑填写同步令牌后重试"
                response.status in setOf(401, 403) -> "电脑拒绝了请求，请检查设置中的同步令牌和电脑连接"
                else -> ApiParser.messageForStatus(response.status, response.body)
            }
            throw ApiException(ApiErrorKind.HTTP, message, response.status)
        }
        return response.body
    }
}

data class WeekBlock(val kind: String, val row: JsonObject, val day: Int, val start: Int, val end: Int)

fun weekMonday(date: LocalDate): LocalDate = date.with(TemporalAdjusters.previousOrSame(DayOfWeek.MONDAY))

fun scheduleDateTime(value: String?): LocalDateTime? = TaskRules.parseNaive(TaskRules.normalizeDue(value))

fun DeviceOverview.termWeek(monday: LocalDate): Int {
    val term = payload.obj("term")
    val today = LocalDate.now(BeijingTime.ZONE)
    val start = if (term?.flag("manual") == true) term.text("start")
        else term?.obj("calendar")?.text("start") ?: term?.text("start")
    val first = runCatching { LocalDate.parse(start) }.getOrNull() ?: run {
        val month = if (today.monthValue >= 9) 9 else 3
        var date = today.withMonth(month).withDayOfMonth(1)
            .with(TemporalAdjusters.nextOrSame(DayOfWeek.MONDAY))
        if (date > today) {
            date = date.withDayOfMonth(1).minusMonths(6).with(TemporalAdjusters.nextOrSame(DayOfWeek.MONDAY))
        }
        date
    }
    return ChronoUnit.WEEKS.between(weekMonday(first), monday).toInt() + 1
}

fun DeviceOverview.weekBlocks(monday: LocalDate): List<WeekBlock> = buildList {
    val week = termWeek(monday)
    val term = payload.obj("term")
    val times = term?.get("times") as? JsonArray
    val defaults = listOf("08:00", "08:55", "09:55", "10:50", "11:45", "13:30",
        "14:25", "15:20", "16:15", "18:30", "19:25", "20:20")
    val periods = times?.map { (it as? JsonPrimitive)?.contentOrNull } ?: defaults
    val duration = term?.text("duration")?.toIntOrNull()?.takeIf { it in 1..120 } ?: 45
    fun period(value: String?): Int? {
        val index = value?.toIntOrNull()?.minus(1) ?: return null
        val time = runCatching { LocalTime.parse(periods.getOrNull(index)) }.getOrNull() ?: return null
        return time.hour * 60 + time.minute
    }
    fun addBlock(kind: String, row: JsonObject, day: Int, from: Int, until: Int) {
        val start = from.coerceAtLeast(0)
        val end = until.coerceAtMost(1440)
        if (day in 0..6 && end > start) add(WeekBlock(kind, row, day, start, end))
    }
    for (entry in payload.rows("timetable")) {
        val sessions = listOf(entry) + entry.rows("alternates").map { JsonObject(entry + it) }
        for (row in sessions) {
            val weeks = row["week_numbers"] as? JsonArray ?: continue
            if (weeks.none { (it as? JsonPrimitive)?.intOrNull == week }) continue
            val day = row.text("day")?.toIntOrNull() ?: continue
            val start = period(row.text("start")) ?: continue
            val end = period(row.text("end")) ?: continue
            addBlock("course", row, day - 1, start, end + duration)
        }
    }
    for ((kind, rows) in listOf("schedule" to schedule, "exam" to payload.rows("exams"))) {
        for (row in rows) {
            val start = scheduleDateTime(row.text("start_at")) ?: continue
            val end = scheduleDateTime(row.text(if (kind == "exam") "due_at" else "end_at"))
                ?.takeIf { it > start } ?: if (kind == "exam") start.plusHours(2) else continue
            for (day in 0..6) {
                val date = monday.plusDays(day.toLong()).atStartOfDay()
                if (end <= date || start >= date.plusDays(1)) continue
                val from = ChronoUnit.MINUTES.between(date, maxOf(start, date)).toInt()
                val until = ChronoUnit.MINUTES.between(date, minOf(end, date.plusDays(1))).toInt()
                addBlock(kind, row, day, from, until)
            }
        }
    }
}
