package org.studyinbox.mobile.core.adapters

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.longOrNull
import org.studyinbox.mobile.core.StudyTask
import org.studyinbox.mobile.core.local.TaskIdentity
import org.studyinbox.mobile.core.local.TaskRules
import java.net.URLEncoder
import java.time.Instant
import java.time.LocalDateTime
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter

private val looseJson = Json { ignoreUnknownKeys = true; isLenient = true }
private val minutes = DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm")

internal fun parseJson(text: String): JsonElement? = runCatching { looseJson.parseToJsonElement(text) }.getOrNull()

internal fun JsonElement?.obj(): JsonObject? = this as? JsonObject

internal fun JsonElement?.arr(): JsonArray? = this as? JsonArray

internal fun JsonObject.el(key: String): JsonElement? = this[key]

internal fun JsonElement?.str(): String? = (this as? JsonPrimitive)?.contentOrNull?.takeIf { it != "null" }

internal fun JsonElement?.bool(): Boolean? = (this as? JsonPrimitive)?.booleanOrNull
    ?: (this as? JsonPrimitive)?.contentOrNull?.let {
        when (it) {
            "true" -> true
            "false" -> false
            else -> null
        }
    }

internal fun JsonElement?.long(): Long? {
    val prim = this as? JsonPrimitive ?: return null
    prim.longOrNull?.let { return it }
    prim.doubleOrNull?.let { return it.toLong() }
    return prim.contentOrNull?.toLongOrNull()
}

internal fun JsonElement?.int(): Int? = (this as? JsonPrimitive)?.intOrNull
    ?: (this as? JsonPrimitive)?.contentOrNull?.toIntOrNull()

private fun htmlUnescape(text: String): String {
    val named = text
        .replace("&nbsp;", " ")
        .replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", "\"")
        .replace("&#39;", "'")
        .replace("&apos;", "'")
    val decimal = Regex("""&#(\d+);""").replace(named) { match ->
        match.groupValues[1].toIntOrNull()?.takeIf { it in 1..0x10FFFF }?.let { Character.toChars(it).concatToString() } ?: match.value
    }
    return Regex("""&#x([0-9a-fA-F]+);""").replace(decimal) { match ->
        match.groupValues[1].toIntOrNull(16)?.takeIf { it in 1..0x10FFFF }?.let { Character.toChars(it).concatToString() } ?: match.value
    }
}

private fun stripTags(text: String): String = htmlUnescape(Regex("""<[^>]+>""").replace(text, "")).trim()

private fun clean(text: String?): String = stripTags(text.orEmpty()).trim()

private fun task(
    source: String,
    nativeId: String?,
    type: String,
    title: String,
    course: String?,
    dueAt: String? = null,
    startAt: String? = null,
    status: String,
    url: String?,
    urlKind: String?,
    now: String,
): StudyTask = StudyTask(
    id = "",
    source = source,
    nativeId = nativeId?.takeIf { it.isNotBlank() },
    type = type,
    title = title,
    course = course?.takeIf { it.isNotBlank() },
    startAt = startAt,
    dueAt = dueAt,
    status = status,
    url = url?.takeIf { it.isNotBlank() },
    urlKind = urlKind,
    sourceState = "ok",
    lastSyncedAt = now,
)

private fun isoMinutesFromEpoch(value: JsonElement?): String? {
    val raw = value.long() ?: value.str()?.toLongOrNull() ?: return null
    if (raw <= 0L) return null
    val seconds = if (raw > 100_000_000_000L) raw / 1000L else raw
    return try {
        Instant.ofEpochSecond(seconds).atOffset(ZoneOffset.ofHours(8)).toLocalDateTime().format(minutes)
    } catch (error: Exception) {
        null
    }
}

private fun dottedIso(text: String?): String? {
    val match = Regex("""(\d{4})\.(\d{2})\.(\d{2})\s+(\d{2}):(\d{2})""").find(text?.trim().orEmpty()) ?: return null
    val (y, mo, d, h, mi) = match.destructured
    return try {
        LocalDateTime.of(y.toInt(), mo.toInt(), d.toInt(), h.toInt(), mi.toInt()).format(DateTimeFormatter.ISO_LOCAL_DATE_TIME)
    } catch (error: Exception) {
        null
    }
}

/** 易班优课：课群作业和考试 HTML。 */
object YibanParser {
    private const val BASE = "https://www.yooc.me"
    private val due = Regex("""截止时间：(\d{4})\.(\d{2})\.(\d{2})\s+(\d{2}):(\d{2})""")
    private val period = Regex("""(\d{4}\.\d{2}\.\d{2} \d{2}:\d{2})\s*-\s*(\d{4}\.\d{2}\.\d{2} \d{2}:\d{2})""")
    private val statusMap = mapOf("进行中" to "todo", "未开始" to "todo", "已完成" to "done", "已结束" to "done", "已过期" to "done")

    fun groups(body: String): List<Pair<String, String>> {
        val items = parseJson(body).obj()?.el("items").arr() ?: return emptyList()
        val out = mutableListOf<Pair<String, String>>()
        for (item in items) {
            val obj = item.obj() ?: continue
            val url = obj.el("url").str().orEmpty()
            val id = Regex("""/group/(\d+)""").find(url)?.groupValues?.get(1) ?: continue
            val name = clean(obj.el("title").str()).removePrefix("课程 ").trim().ifBlank { "课群$id" }
            out += id to name
        }
        return out
    }

    fun homeworks(page: String): List<YibanHomework> {
        val out = mutableListOf<YibanHomework>()
        for (block in Regex("""<li\b[^>]*>(.*?)</li>""", RegexOption.DOT_MATCHES_ALL).findAll(page)) {
            val text = block.groupValues[1]
            if ("hw-title" !in text) continue
            val title = clean(Regex("""<p class="hw-title"[^>]*>(.*?)</p>""", RegexOption.DOT_MATCHES_ALL).find(text)?.groupValues?.get(1))
            if (title.isBlank()) continue
            val flow = clean(Regex("""<p class="flow"[^>]*>(.*?)</p>""", RegexOption.DOT_MATCHES_ALL).find(text)?.groupValues?.get(1))
            val href = Regex("""href="([^"]*/homework/\d+/detail)"""").find(text)?.groupValues?.get(1).orEmpty()
            out += YibanHomework(title, flow, href)
        }
        return out
    }

    fun exams(page: String): List<YibanExam> {
        val out = mutableListOf<YibanExam>()
        val blocks = Regex("""<li\b[^>]*data-exam-id="(\d+)"[^>]*>(.*?)</li>""", RegexOption.DOT_MATCHES_ALL)
        for (block in blocks.findAll(page)) {
            val id = block.groupValues[1]
            val text = block.groupValues[2]
            val title = clean(Regex("""<p title="([^"]*)"""").find(text)?.groupValues?.get(1))
            if (title.isBlank()) continue
            val status = clean(Regex("""<span class="status"[^>]*>(.*?)</span>""", RegexOption.DOT_MATCHES_ALL).find(text)?.groupValues?.get(1))
            var periodText = ""
            for (p in Regex("""<p class="bgc[^"]*"[^>]*>(.*?)</p>""", RegexOption.DOT_MATCHES_ALL).findAll(text)) {
                val value = clean(p.groupValues[1])
                if (period.containsMatchIn(value)) {
                    periodText = value
                    break
                }
            }
            out += YibanExam(id, title, status, periodText)
        }
        return out
    }

    fun submission(detailHtml: String?): Pair<String, String?> {
        if (detailHtml.isNullOrBlank()) return "unknown" to null
        val dueMatch = due.find(detailHtml)
        val dueIso = dueMatch?.let { dottedIso("${it.groupValues[1]}.${it.groupValues[2]}.${it.groupValues[3]} ${it.groupValues[4]}:${it.groupValues[5]}") }
        val resubmit = Regex(
            """class="submit-hw"[^>]*value=["'](?:重新提交|修改提交|再次提交)["']|value=["'](?:重新提交|修改提交|再次提交)["'][^>]*class="submit-hw"""",
            RegexOption.IGNORE_CASE,
        )
        if (resubmit.containsMatchIn(detailHtml)) return "done" to dueIso
        val area = Regex(
            """<textarea\b[^>]*(?:name=["']content["']|class=["'][^"']*wygiwys[^"']*["'])[^>]*>(.*?)</textarea>""",
            setOf(RegexOption.DOT_MATCHES_ALL, RegexOption.IGNORE_CASE),
        ).find(detailHtml)
        if (area != null) return (if (clean(area.groupValues[1]).isNotEmpty()) "done" else "todo") to dueIso
        val submit = Regex(
            """class="submit-hw"[^>]*value=["'](?:提交|提交作业)["']|value=["'](?:提交|提交作业)["'][^>]*class="submit-hw"""",
            RegexOption.IGNORE_CASE,
        )
        if ("no-work" in detailHtml || submit.containsMatchIn(detailHtml) || "未提交" in detailHtml) return "todo" to dueIso
        return "unknown" to dueIso
    }

    fun tasks(
        groupId: String,
        groupName: String,
        homeworkPage: String,
        examPage: String,
        details: Map<String, String?>,
        now: String,
    ): List<StudyTask> {
        val course = groupNameFrom(homeworkPage.ifBlank { examPage }, groupName)
        val out = mutableListOf<StudyTask>()
        for (row in homeworks(homeworkPage)) {
            val dueMatch = due.find(row.flow)
            val listDue = dueMatch?.let { dottedIso("${it.groupValues[1]}.${it.groupValues[2]}.${it.groupValues[3]} ${it.groupValues[4]}:${it.groupValues[5]}") }
            val full = absUrl(row.href)
            val (status, detailDue) = submission(details[full])
            val wid = Regex("""/homework/(\d+)""").find(row.href)?.groupValues?.get(1)
            out += task(
                source = "yiban",
                nativeId = if (wid != null) "hw:$groupId:$wid" else null,
                type = "homework",
                title = row.title,
                course = course,
                dueAt = listDue ?: detailDue,
                status = status,
                url = full.ifBlank { "$BASE/group/$groupId/homeworks" },
                urlKind = if (full.isBlank()) "course" else "detail",
                now = now,
            )
        }
        for (row in exams(examPage)) {
            val span = period.find(row.period)
            val label = row.status.replace("【", "").replace("】", "").trim()
            out += task(
                source = "yiban",
                nativeId = "exam:$groupId:${row.id}",
                type = "exam",
                title = row.title,
                course = course,
                startAt = span?.let { dottedIso(it.groupValues[1]) },
                dueAt = span?.let { dottedIso(it.groupValues[2]) },
                status = statusMap[label] ?: "unknown",
                url = "https://exam.yooc.me/group/$groupId/exam/${row.id}",
                urlKind = "detail",
                now = now,
            )
        }
        return out
    }

    private fun groupNameFrom(page: String, fallback: String): String {
        val title = Regex("""<title>\s*(.*?)\s*</title>""", RegexOption.DOT_MATCHES_ALL).find(page)?.groupValues?.get(1)
            ?: return fallback
        val head = clean(title).split(Regex("""\s+-\s+|\s*\|\s*""")).firstOrNull().orEmpty()
        return head.removePrefix("课程 ").trim().ifBlank { fallback }
    }

    private fun absUrl(href: String): String {
        val text = href.trim()
        if (text.isEmpty()) return ""
        if (text.startsWith("http://") || text.startsWith("https://")) return text
        return BASE + if (text.startsWith("/")) text else "/$text"
    }
}

data class YibanHomework(val title: String, val flow: String, val href: String)
data class YibanExam(val id: String, val title: String, val status: String, val period: String)

/** 雨课堂：课程、待考、待办和学习日志。网课进度不写入 v1 任务。 */
object YuketangParser {
    private const val BASE = "https://www.yuketang.cn"
    private val homeworkHints = listOf("作业", "实验报告", "实验", "报告", "论文")

    fun classrooms(body: String): Map<String, String>? {
        val root = parseJson(body).obj() ?: return null
        val rows = root.el("data").obj()?.el("list").arr() ?: return null
        val names = linkedMapOf<String, String>()
        for (row in rows) {
            val obj = row.obj() ?: continue
            val cid = identifier(obj.el("classroom_id"))
            val course = obj.el("course").obj()?.el("name").str()
            val display = course?.trim()?.takeIf { it.isNotEmpty() } ?: obj.el("name").str()?.trim()
            if (cid.isNotEmpty() && !display.isNullOrEmpty()) names[cid] = display
        }
        return names
    }

    fun tasksFromCourseList(classrooms: Map<String, String>, now: String): List<StudyTask> =
        classrooms.map { (cid, display) ->
            task(
                source = "yuketang",
                nativeId = "course:$cid",
                type = "course",
                title = display,
                course = display,
                status = "unknown",
                url = courseUrl(cid),
                urlKind = "course",
                now = now,
            )
        }

    fun upcoming(body: String, now: String): List<StudyTask> {
        val rows = parseJson(body).obj()?.el("data").obj()?.el("upcomingExam").arr() ?: return emptyList()
        val out = mutableListOf<StudyTask>()
        for (row in rows) {
            val exam = row.obj() ?: continue
            val title = exam.el("title").str() ?: exam.el("name").str() ?: exam.el("exam_name").str() ?: continue
            if (title.isBlank()) continue
            val native = exam.el("id").str() ?: exam.el("exam_id").str() ?: exam.el("classroom_id").str()
            out += task(
                source = "yuketang",
                nativeId = native,
                type = "exam",
                title = title.trim(),
                course = exam.el("course_name").str() ?: exam.el("classroom_name").str(),
                startAt = examStart(exam),
                dueAt = iso(exam.el("end_time")) ?: iso(exam.el("exam_end_time")) ?: iso(exam.el("endTime")) ?: iso(exam.el("start_time")),
                status = "todo",
                url = "$BASE/v2/web/index",
                urlKind = "notice",
                now = now,
            )
        }
        return out
    }

    fun activities(cid: String, display: String, todoBody: String?, logBody: String?, now: String): List<StudyTask> {
        val seen = mutableSetOf<String>()
        val out = mutableListOf<StudyTask>()
        val todos = parseJson(todoBody.orEmpty()).obj()?.el("data").obj()?.el("result").arr()
        if (todos != null) {
            for (row in todos) {
                val item = row.obj() ?: continue
                val (mapped, key) = mapTodo(cid, display, item, now)
                if (key != null) seen += key
                if (mapped != null) out += mapped
            }
        }
        val logs = parseJson(logBody.orEmpty()).obj()?.el("data").obj()?.el("activities").arr()
        if (logs != null) {
            for (row in logs) {
                val act = row.obj() ?: continue
                val (mapped, key) = mapLog(cid, display, act, now)
                if (mapped == null) continue
                if (key != null && key in seen) continue
                if (key != null) seen += key
                out += mapped
            }
        }
        return out
    }

    fun skuId(body: String): String? {
        val list = parseJson(body).obj()?.el("data").obj()?.el("data_list").arr() ?: return null
        val first = list.firstOrNull().obj() ?: return null
        return identifier(first.el("sku_id")).ifBlank { null }
    }

    private fun mapTodo(cid: String, display: String, item: JsonObject, now: String): Pair<StudyTask?, String?> {
        val name = item.el("name").str()?.trim().orEmpty()
        if (name.isEmpty()) return null to null
        val leafId = identifier(item.el("leaf_id"))
        val leafTypeId = identifier(item.el("leaf_type_id"))
        val rawType = typeCode(item.el("type"))
        val fallback = courseUrl(cid)
        val taskType: String
        val url: String
        val urlKind: String
        when (rawType) {
            5, 20 -> {
                taskType = "exam"
                url = fallback
                urlKind = "notice"
            }
            4, 6 -> {
                taskType = "homework"
                val safe = safeDetail(item.el("link_url").str(), fallback)
                url = safe.first
                urlKind = safe.second
            }
            9 -> {
                taskType = "notice"
                url = fallback
                urlKind = "notice"
            }
            else -> {
                taskType = if (homeworkHints.any { it in name }) "homework" else "course"
                val safe = safeDetail(item.el("link_url").str(), fallback)
                url = safe.first
                urlKind = safe.second
            }
        }
        var due = iso(item.el("score_deadline_ts")) ?: iso(item.el("score_deadline"))
        val start = if (taskType == "exam") {
            due = due ?: iso(item.el("end_time")) ?: iso(item.el("exam_end_time")) ?: iso(item.el("endTime"))
            examStart(item)
        } else {
            iso(item.el("publish_time_ts")) ?: iso(item.el("publish_time"))
        }
        val dedup = leafTypeId.ifBlank { leafId }.ifBlank { null }
        if (taskType == "homework" && TaskRules.isChapterQuizOrExercise(name)) return null to dedup
        return task(
            source = "yuketang",
            nativeId = "todo:$cid:${leafId.ifBlank { leafTypeId.ifBlank { name } }}",
            type = taskType,
            title = name,
            course = display,
            startAt = start,
            dueAt = due,
            status = "todo",
            url = url,
            urlKind = urlKind,
            now = now,
        ) to dedup
    }

    private fun mapLog(cid: String, display: String, act: JsonObject, now: String): Pair<StudyTask?, String?> {
        val title = act.el("title").str()?.trim().orEmpty()
        if (title.isEmpty()) return null to null
        val actId = identifier(act.el("id"))
        val cwId = identifier(act.el("courseware_id"))
        val rawType = typeCode(act.el("type"))
        val fallback = courseUrl(cid)
        var due = iso(act.el("end_time")) ?: iso(act.el("deadline")) ?: iso(act.el("score_deadline"))
        var start = iso(act.el("create_time"))
        val taskType: String
        val urlKind: String
        val status: String
        when (rawType) {
            3, 5, 20 -> {
                taskType = "exam"
                start = examStart(act)
                due = due ?: iso(act.el("exam_end_time")) ?: iso(act.el("endTime"))
                urlKind = "notice"
                status = finished(act.el("is_finished"))
            }
            4, 6, 17 -> {
                taskType = "homework"
                urlKind = "course"
                status = finished(act.el("is_finished"))
            }
            15 -> {
                taskType = if (homeworkHints.any { it in title }) "homework" else "course"
                urlKind = "course"
                status = finished(act.el("is_finished"))
            }
            9 -> {
                taskType = "notice"
                urlKind = "notice"
                status = finished(act.el("hasRead"))
            }
            14 -> {
                taskType = "course"
                urlKind = "course"
                status = when {
                    act.el("attend_status").bool() == false -> "todo"
                    act.el("attend_status").bool() == true || act.el("is_finished").bool() == true -> "done"
                    else -> "unknown"
                }
            }
            else -> {
                taskType = if (homeworkHints.any { it in title }) "homework" else "course"
                urlKind = "course"
                status = finished(act.el("is_finished"))
            }
        }
        val dedup = cwId.ifBlank { actId }.ifBlank { null }
        if (taskType == "homework" && TaskRules.isChapterQuizOrExercise(title)) return null to dedup
        return task(
            source = "yuketang",
            nativeId = "act:$cid:${actId.ifBlank { cwId.ifBlank { title } }}",
            type = taskType,
            title = title,
            course = display,
            startAt = start,
            dueAt = due,
            status = status,
            url = fallback,
            urlKind = urlKind,
            now = now,
        ) to dedup
    }

    private fun finished(value: JsonElement?): String = when (value.bool()) {
        true -> "done"
        false -> "todo"
        null -> "unknown"
    }

    private fun examStart(row: JsonObject): String? =
        iso(row.el("start_time")) ?: iso(row.el("exam_start_time")) ?: iso(row.el("startTime"))

    private fun courseUrl(cid: String) = "$BASE/v2/web/studentLog/$cid?university_id=2962&platform_id=3"

    private fun safeDetail(raw: String?, fallback: String): Pair<String, String> {
        val text = raw?.trim().orEmpty()
        if (text.startsWith("https://www.yuketang.cn/") || text.startsWith("http://www.yuketang.cn/")) return text to "detail"
        return fallback to "course"
    }

    private fun identifier(value: JsonElement?): String {
        val text = value.str()?.trim().orEmpty()
        if (text.isEmpty()) return ""
        if (text.any { it.code > 0x7f || (!it.isLetterOrDigit() && it != '-' && it != '_') }) return ""
        return text
    }

    private fun typeCode(value: JsonElement?): Int? {
        val prim = value as? JsonPrimitive ?: return null
        prim.intOrNull?.let { return it }
        prim.doubleOrNull?.let { if (it % 1.0 == 0.0) return it.toInt() }
        return prim.contentOrNull?.toIntOrNull()
    }

    private fun iso(value: JsonElement?): String? {
        if (value == null) return null
        value.long()?.let { return isoMinutesFromEpoch(value) }
        val text = value.str()?.trim().orEmpty()
        if (text.isEmpty() || text == "0") return null
        text.toLongOrNull()?.let { return isoMinutesFromEpoch(JsonPrimitive(it)) }
        val normalized = TaskRules.normalizeDue(text) ?: return null
        return normalized.take(16)
    }
}

/** 教务考试。课表和成绩只参与考试是否已结束的判断，不写入 v1 同步。 */
object JwParser {
    const val EXAM_NOTICE_URL = "https://jwglxt.zstu.edu.cn/jwglxt/kwgl/kscx_cxXsksxxIndex.html?gnmkdm=N358105&layout=default"
    private val unreleased = listOf("未放开", "不可查", "未公布", "待定", "暂未")
    private val time = Regex(
        """(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?(?:\s*第\d+场)?\s*[（(\s]?\s*(\d{1,2})[:：](\d{2})(?:\s*[-~至]\s*(\d{1,2})[:：](\d{2}))?""",
    )

    fun guessTerm(year: Int, month: Int): Pair<String, String> =
        if (month >= 8) year.toString() to "3" else (year - 1).toString() to "12"

    fun batchNames(body: String): List<Pair<String, String>> {
        val rows = parseJson(body).arr() ?: return emptyList()
        val out = mutableListOf<Pair<String, String>>()
        for (rowEl in rows) {
            val row = rowEl.obj() ?: continue
            val name = row.el("KSMC").str()?.trim()?.ifBlank { null } ?: row.el("ksmc").str()?.trim().orEmpty()
            val id = row.el("KSMCDMB_ID").str()?.trim()?.ifBlank { null } ?: row.el("ksmcdmb_id").str()?.trim().orEmpty()
            if (name.isNotEmpty() && id.isNotEmpty()) out += name to id
        }
        return out
    }

    fun sessionTimes(body: String): List<String> {
        val rows = parseJson(body).arr() ?: return emptyList()
        return rows.mapNotNull { it.obj()?.el("kssj").str()?.trim()?.takeIf { text -> text.isNotEmpty() } }
    }

    fun parseExamTime(raw: String?): Pair<String?, String?> {
        val text = raw?.trim().orEmpty()
        if (text.isEmpty() || unreleased.any { it in text }) return null to null
        val match = time.find(text) ?: return null to null
        val y = match.groupValues[1].toInt()
        val mo = match.groupValues[2].toInt()
        val d = match.groupValues[3].toInt()
        val sh = match.groupValues[4].toInt()
        val sm = match.groupValues[5].toInt()
        val start = try {
            LocalDateTime.of(y, mo, d, sh, sm).format(DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss"))
        } catch (error: Exception) {
            return null to null
        }
        val eh = match.groupValues[6]
        val em = match.groupValues[7]
        val end = if (eh.isNotBlank() && em.isNotBlank()) {
            try {
                LocalDateTime.of(y, mo, d, eh.toInt(), em.toInt()).format(DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss"))
            } catch (error: Exception) {
                null
            }
        } else {
            null
        }
        return start to end
    }

    fun exams(body: String, scoreBody: String?, batchSessions: Map<String, List<String>>, now: String): List<StudyTask> {
        val items = parseJson(body).obj()?.el("items").arr() ?: return emptyList()
        val graded = gradedKeys(scoreBody)
        val nowDt = TaskRules.parseNaive(now) ?: LocalDateTime.now()
        val seen = mutableSetOf<String>()
        val out = mutableListOf<StudyTask>()
        for (rowEl in items) {
            val item = rowEl.obj() ?: continue
            val kcmc = item.el("kcmc").str()?.trim().orEmpty()
            val ksmc = item.el("ksmc").str()?.trim().orEmpty()
            if (kcmc.isEmpty() && ksmc.isEmpty()) continue
            val title = if (ksmc.isNotEmpty() && kcmc.isNotEmpty() && kcmc !in ksmc) "$ksmc · $kcmc" else ksmc.ifBlank { kcmc }
            var (start, end) = parseExamTime(item.el("kssj").str())
            var due = start
            var status = if (examEnded(start, end, nowDt)) "done" else "todo"
            if (status != "done" && graded.isNotEmpty()) {
                val xnm = item.el("xnm").str()?.trim().orEmpty()
                val xqm = item.el("xqm").str()?.trim().orEmpty()
                for (field in listOf("jxbmc", "kch", "kcmc")) {
                    val value = item.el(field).str()?.trim().orEmpty()
                    if (value.isNotEmpty() && (("$xnm|$xqm|$field:$value") in graded || ("||$field:$value") in graded)) {
                        status = "done"
                        break
                    }
                }
            }
            if (status != "done" && start == null && batchSessions.isNotEmpty()) {
                val sessions = matchBatch(ksmc, batchSessions)
                val parsed = sessions.map { parseExamTime(it) }
                if (parsed.isNotEmpty() && parsed.all { examEnded(it.first, it.second, nowDt) }) {
                    status = "done"
                    if (parsed.size == 1) {
                        start = parsed[0].first
                        due = start
                    }
                }
            }
            val sjbh = item.el("sjbh").str()?.trim().orEmpty()
            val native = if (sjbh.isNotEmpty()) {
                "exam:${TaskIdentity.sha1Hex(sjbh).take(12)}"
            } else {
                val key = listOf(item.el("xnm").str(), item.el("xqm").str(), item.el("kch").str(), ksmc, kcmc).joinToString("|") { it?.trim().orEmpty() }
                "exam:${TaskIdentity.sha1Hex(key).take(12)}"
            }
            if (native in seen) continue
            seen += native
            out += task(
                source = "jw",
                nativeId = native,
                type = "exam",
                title = title,
                course = kcmc.ifBlank { null },
                startAt = start,
                dueAt = due,
                status = status,
                url = EXAM_NOTICE_URL,
                urlKind = "notice",
                now = now,
            )
        }
        return out
    }

    private fun gradedKeys(scoreBody: String?): Set<String> {
        val items = parseJson(scoreBody.orEmpty()).obj()?.el("items").arr() ?: return emptySet()
        val keys = mutableSetOf<String>()
        for (rowEl in items) {
            val row = rowEl.obj() ?: continue
            if (row.el("cjsfzf").str()?.trim() == "是") continue
            if (!numericScore(row.el("cj")) && !numericScore(row.el("bfzcj"))) continue
            val xnm = row.el("xnm").str()?.trim().orEmpty()
            val xqm = row.el("xqm").str()?.trim().orEmpty()
            for (field in listOf("jxbmc", "kch", "kcmc")) {
                val value = row.el(field).str()?.trim().orEmpty()
                if (value.isEmpty()) continue
                keys += "$xnm|$xqm|$field:$value"
                if (xnm.isEmpty() && xqm.isEmpty()) keys += "||$field:$value"
            }
        }
        return keys
    }

    private fun numericScore(value: JsonElement?): Boolean {
        val text = value.str()?.trim().orEmpty()
        if (text.isEmpty() || !text.all { it.isDigit() || it == '.' || it == '-' }) return false
        return text.toDoubleOrNull()?.let { it.isFinite() && it > 0.0 } == true
    }

    private fun matchBatch(ksmc: String, batches: Map<String, List<String>>): List<String> {
        if (ksmc.isBlank()) return emptyList()
        batches[ksmc]?.let { return it }
        return batches.entries.firstOrNull { (name, _) -> name.startsWith(ksmc) || ksmc.startsWith(name) }?.value.orEmpty()
    }

    private fun examEnded(start: String?, end: String?, now: LocalDateTime): Boolean {
        val startDt = TaskRules.parseNaive(start) ?: return false
        val endDt = TaskRules.parseNaive(end)
        if (endDt != null && endDt > startDt) return !endDt.isAfter(now)
        return startDt.toLocalDate() < now.toLocalDate()
    }
}

/** 中国大学 MOOC：考试任务。章节视频不进入 v1。 */
object MoocParser {
    private const val BASE = "https://www.icourse163.org"

    fun needsReauth(body: String): Boolean {
        val code = parseJson(body).obj()?.el("code")
        val text = code.str()
        return text != "0" && code.int() != 0
    }

    fun learnedCourses(body: String): Pair<List<MoocCourse>, Boolean> {
        if (needsReauth(body)) return emptyList<MoocCourse>() to false
        val result = parseJson(body).obj()?.el("result").obj() ?: return emptyList<MoocCourse>() to false
        val rows = result.el("result").arr() ?: return emptyList<MoocCourse>() to false
        val pagination = result.el("pagination").obj()
        val courses = mutableListOf<MoocCourse>()
        for (rowEl in rows) {
            val item = rowEl.obj() ?: continue
            val id = item.el("id").str() ?: item.el("id").long()?.toString() ?: continue
            val school = item.el("schoolPanel").obj()?.el("shortName").str()?.trim().orEmpty()
            val slug = if (school.isNotEmpty()) "$school-$id" else id
            val tid = item.el("termPanel").obj()?.el("id")?.let { it.str() ?: it.long()?.toString() }
            courses += MoocCourse(slug, item.el("name").str()?.trim().orEmpty(), tid)
        }
        val pageSize = pagination?.el("pageSize").int() ?: pagination?.el("psize").int() ?: 20
        val pageIndex = pagination?.el("pageIndex").int() ?: pagination?.el("page").int() ?: 1
        val total = pagination?.el("totlePageCount").int() ?: pagination?.el("totalPageCount").int() ?: pagination?.el("pageCount").int()
        val more = if (total != null) pageIndex < total else pageSize > 0 && rows.size >= pageSize
        return courses to more
    }

    fun exams(courseSlug: String, courseName: String, termId: String?, body: String, now: String): List<StudyTask> {
        val result = parseJson(body).obj()?.el("result") ?: return emptyList()
        val rows = result.arr() ?: result.obj()?.el("list").arr() ?: return emptyList()
        val examUrl = buildString {
            append("$BASE/learn/$courseSlug")
            if (!termId.isNullOrBlank()) append("?tid=$termId")
            append("#/learn/examlist")
        }
        val out = mutableListOf<StudyTask>()
        for (rowEl in rows) {
            val row = rowEl.obj() ?: continue
            val title = row.el("name").str()?.trim()?.ifBlank { null } ?: row.el("title").str()?.trim() ?: continue
            val eid = row.el("id").str() ?: row.el("id").long()?.toString() ?: row.el("examId").str() ?: title
            val status = when {
                row.el("finished").bool() == true || row.el("submitted").bool() == true || row.el("userScore") != null && row.el("userScore") !is kotlinx.serialization.json.JsonNull -> "done"
                row.el("finished").bool() == false || row.el("submitted").bool() == false -> "todo"
                else -> "unknown"
            }
            out += task(
                source = "mooc",
                nativeId = "exam:$courseSlug:$eid",
                type = "exam",
                title = title,
                course = courseName,
                startAt = isoMinutesFromEpoch(row.el("startTime")) ?: isoMinutesFromEpoch(row.el("releaseTime")),
                dueAt = isoMinutesFromEpoch(row.el("deadline")) ?: isoMinutesFromEpoch(row.el("endTime")),
                status = status,
                url = examUrl,
                urlKind = "notice",
                now = now,
            )
        }
        return out
    }
}

data class MoocCourse(val slug: String, val name: String, val termId: String?)

/** 学习通：课程 JSON、作业列表 HTML、考试列表 HTML。缺 enc 的页面由 WebView 再取一次。 */
object ChaoxingParser {
    private val remain = Regex("""剩余\s*(?:(?<d>\d+)\s*天\s*)?(?:(?<h>\d+)\s*小时\s*)?(?:(?<m>\d+)\s*分钟?)?""")
    private val statusMap = mapOf(
        "未交" to "todo",
        "未提交" to "todo",
        "打回" to "todo",
        "已打回" to "todo",
        "重做" to "todo",
        "待批阅" to "done",
        "已提交" to "done",
        "已完成" to "done",
        "已批阅" to "done",
    )
    private val examStatus = statusMap + mapOf("未开始" to "todo", "待做" to "todo", "已结束" to "done", "已过期" to "done")
    private val examTime = Regex("""(\d{4})-(\d{1,2})-(\d{1,2})[ T](\d{1,2}):(\d{2})(?::(\d{2}))?""")

    fun courses(body: String): List<ChaoxingCourse>? {
        val root = parseJson(body).obj() ?: return null
        if (root.el("result").int() == 0) return null
        val out = mutableListOf<ChaoxingCourse>()
        for (ch in root.el("channelList").arr().orEmpty()) {
            val content = ch.obj()?.el("content").obj() ?: continue
            val course = content.el("course").obj()?.el("data").arr()?.firstOrNull().obj() ?: continue
            val name = course.el("name").str()?.trim().orEmpty()
            val courseId = course.el("id").str() ?: course.el("id").long()?.toString() ?: continue
            val clazzId = content.el("id").str() ?: content.el("id").long()?.toString() ?: continue
            val cpi = content.el("cpi").str() ?: content.el("cpi").long()?.toString() ?: ""
            if (name.isNotEmpty()) out += ChaoxingCourse(name, courseId, clazzId, cpi)
        }
        return out
    }

    fun hiddenInputs(page: String): Map<String, String> {
        val found = linkedMapOf<String, String>()
        for (match in Regex("""<input\b([^>]*)>""", RegexOption.IGNORE_CASE).findAll(page)) {
            val attrs = match.groupValues[1]
            val value = Regex("""\bvalue=["']([^"']*)["']""", RegexOption.IGNORE_CASE).find(attrs)?.groupValues?.get(1) ?: continue
            val decoded = htmlUnescape(value)
            val id = Regex("""\bid=["']([^"']+)["']""", RegexOption.IGNORE_CASE).find(attrs)?.groupValues?.get(1)
            val name = Regex("""\bname=["']([^"']+)["']""", RegexOption.IGNORE_CASE).find(attrs)?.groupValues?.get(1)
            if (id != null && id !in found) found[id] = decoded
            if (name != null && name !in found) found[name] = decoded
        }
        return found
    }

    fun workUrl(course: ChaoxingCourse, page: String, finalUrl: String): String? {
        val fields = hiddenInputs(page)
        val queryEnc = Regex("""[?&]enc=([^&]+)""").find(finalUrl)?.groupValues?.get(1).orEmpty()
        val enc = fields["enc"].orEmpty().ifBlank { queryEnc }
        val workEnc = fields["workEnc"].orEmpty()
        val cpi = fields["cpi"].orEmpty().ifBlank { course.cpi }
        if (enc.isBlank() || workEnc.isBlank() || cpi.isBlank()) return null
        return "https://mooc1.chaoxing.com/mooc2/work/list?" + form(
            mapOf("courseId" to course.courseId, "classId" to course.clazzId, "cpi" to cpi, "ut" to "s", "enc" to workEnc),
        )
    }

    fun examListUrl(course: ChaoxingCourse, page: String): String? {
        val fields = hiddenInputs(page)
        val examEnc = fields["examEnc"].orEmpty()
        val cpi = fields["cpi"].orEmpty().ifBlank { course.cpi }
        if (examEnc.isBlank() || cpi.isBlank()) return null
        return "https://mooc1.chaoxing.com/exam-ans/mooc2/exam/exam-list?" + form(
            mapOf("courseid" to course.courseId, "clazzid" to course.clazzId, "cpi" to cpi, "ut" to "s", "enc" to examEnc),
        )
    }

    fun middleUrl(course: ChaoxingCourse): String =
        "https://mooc1.chaoxing.com/mooc-ans/visit/stucoursemiddle?courseid=${course.courseId}&clazzid=${course.clazzId}&vc=1&cpi=${course.cpi}&ismooc2=1&v=2"

    fun works(page: String, course: ChaoxingCourse, now: String): List<StudyTask> {
        val rows = mutableListOf<StudyTask>()
        val li = Regex("""<li\b[^>]*\bdata="([^"]+)"[^>]*>(.*?)</li>""", RegexOption.DOT_MATCHES_ALL)
        for (match in li.findAll(page)) {
            val url = htmlUnescape(match.groupValues[1])
            val block = match.groupValues[2]
            val titleRaw = Regex("""<p class="overHidden2[^"]*"[^>]*>(.*?)</p>""", RegexOption.DOT_MATCHES_ALL).find(block)?.groupValues?.get(1)
            val title = clean(titleRaw)
            if (title.isBlank()) continue
            val statusRaw = clean(Regex("""<p class="status[^"]*"[^>]*>(.*?)</p>""", RegexOption.DOT_MATCHES_ALL).find(block)?.groupValues?.get(1))
            val text = htmlUnescape(Regex("""<[^>]+>""").replace(block, " "))
            val dueAt = dueFromText(text, now)
            if (TaskRules.isChapterQuizOrExercise(title)) continue
            val workId = Regex("""workId=(\d+)""").find(url)?.groupValues?.get(1).orEmpty()
            val detail = when {
                url.startsWith("/") -> "https://mooc1.chaoxing.com$url"
                url.isNotBlank() -> url
                else -> middleUrl(course)
            }
            rows += task(
                source = "chaoxing",
                nativeId = workId.takeIf { it.isNotEmpty() }?.let { "${course.courseId}:$it" },
                type = "homework",
                title = title,
                course = course.name,
                dueAt = dueAt,
                status = statusMap[statusRaw] ?: "unknown",
                url = detail,
                urlKind = if (url.isBlank()) "course" else "detail",
                now = now,
            )
        }
        return rows
    }

    fun exams(page: String, course: ChaoxingCourse, now: String): List<StudyTask> {
        val out = mutableListOf<StudyTask>()
        for (blockMatch in Regex("""<li\b[^>]*>(.*?)</li>""", RegexOption.DOT_MATCHES_ALL).findAll(page)) {
            val block = blockMatch.groupValues[1]
            val titleMatch = Regex("""<p[^>]*class="[^"]*overHidden2[^"]*"[^>]*>(.*?)</p>""", RegexOption.DOT_MATCHES_ALL).find(block)
                ?: Regex("""title="([^"]+)"""").find(block)
                ?: continue
            val title = clean(titleMatch.groupValues[1])
            if (title.isBlank()) continue
            val statusText = clean(Regex("""<p[^>]*class="[^"]*status[^"]*"[^>]*>(.*?)</p>""", RegexOption.DOT_MATCHES_ALL).find(block)?.groupValues?.get(1))
            val onclick = htmlUnescape(Regex("""onclick="([^"]*)"""").find(block)?.groupValues?.get(1).orEmpty())
            val go = Regex("""goTest\(([^)]*)\)""").find(onclick)
            val answer = Regex("""viewExamAnswer\(([^)]*)\)""").find(onclick)
            val item = if (go != null) {
                val args = go.groupValues[1].split(',').map { it.trim().trim('\'', '"') }
                if (args.size < 5) continue
                val examId = args[1]
                val url = "https://mooc1.chaoxing.com/exam-ans/exam/test/examcode/examnotes?" + form(
                    mapOf("courseId" to course.courseId, "classId" to course.clazzId, "examId" to examId, "cpi" to course.cpi),
                )
                examTask(course, examId, title, examTimeIso(args[3]), examStatus[statusText] ?: "todo", url, now)
            } else if (answer != null) {
                val args = answer.groupValues[1].split(',').map { it.trim().trim('\'', '"') }
                if (args.size < 2) continue
                val examId = args[0]
                val answerId = args[1]
                val url = "https://mooc1.chaoxing.com/exam-ans/exam/test/look?" + form(
                    mapOf(
                        "courseId" to course.courseId,
                        "classId" to course.clazzId,
                        "examId" to examId,
                        "examAnswerId" to answerId,
                        "cpi" to course.cpi,
                    ),
                )
                val dueAt = dueFromText(htmlUnescape(Regex("""<[^>]+>""").replace(block, " ")), now)
                examTask(course, examId, title, dueAt, examStatus[statusText] ?: "done", url, now)
            } else {
                null
            }
            if (item != null) out += item
        }
        return out
    }

    fun looksLikeLogin(url: String, body: String): Boolean {
        if ("passport2.chaoxing.com" in url) return true
        val low = body.lowercase()
        val hasLogin = "用户登录" in body || "请先登录" in body || "请登录" in body || "passport" in low
        val hasSecret = "密码" in body || "password" in low
        return hasLogin && hasSecret
    }

    private fun examTask(course: ChaoxingCourse, examId: String, title: String, dueAt: String?, status: String, url: String, now: String) =
        task(
            source = "chaoxing",
            nativeId = "exam:${course.courseId}:$examId",
            type = "exam",
            title = title,
            course = course.name,
            dueAt = dueAt,
            status = status,
            url = url,
            urlKind = "detail",
            now = now,
        )

    private fun dueFromText(text: String, now: String): String? {
        for (match in remain.findAll(text)) {
            val d = match.groups["d"]?.value
            val h = match.groups["h"]?.value
            val m = match.groups["m"]?.value
            if (d == null && h == null && m == null) continue
            val base = TaskRules.parseNaive(now) ?: continue
            return base.plusDays(d?.toLong() ?: 0L).plusHours(h?.toLong() ?: 0L).plusMinutes(m?.toLong() ?: 0L)
                .withSecond(0).withNano(0).format(DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss"))
        }
        return null
    }

    private fun examTimeIso(text: String?): String? {
        val match = examTime.find(text.orEmpty()) ?: return null
        return try {
            LocalDateTime.of(
                match.groupValues[1].toInt(),
                match.groupValues[2].toInt(),
                match.groupValues[3].toInt(),
                match.groupValues[4].toInt(),
                match.groupValues[5].toInt(),
                match.groupValues[6].toIntOrNull() ?: 0,
            ).format(DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss"))
        } catch (error: Exception) {
            null
        }
    }

    private fun form(values: Map<String, String>): String =
        values.entries.joinToString("&") { (key, value) ->
            URLEncoder.encode(key, Charsets.UTF_8) + "=" + URLEncoder.encode(value, Charsets.UTF_8)
        }
}

data class ChaoxingCourse(val name: String, val courseId: String, val clazzId: String, val cpi: String)
