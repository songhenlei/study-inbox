package org.studyinbox.mobile.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.studyinbox.mobile.PcOverviewState
import org.studyinbox.mobile.StudyInboxAndroidViewModel
import org.studyinbox.mobile.core.*
import org.studyinbox.mobile.core.local.TaskRules
import java.time.LocalDate

@Composable
fun OverviewHeader(state: PcOverviewState, refresh: () -> Unit, connected: Boolean) {
    if (!connected) {
        Text(PC_ADDRESS_REQUIRED, Modifier.padding(horizontal = 16.dp), style = MaterialTheme.typography.bodySmall)
        return
    }
    Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
        val label = when {
            state.loading -> "正在刷新数据…"
            state.online -> null
            state.snapshot != null -> "离线 · 显示上次数据"
            else -> if (state.error == null) "暂无数据" else null
        }
        Box(Modifier.weight(1f)) {
            if (label != null) Text(label, style = MaterialTheme.typography.bodySmall)
        }
        TextButton(onClick = refresh, enabled = !state.loading) { Text("刷新数据") }
    }
    state.error?.let {
        Text(it, Modifier.padding(horizontal = 16.dp), color = MaterialTheme.colorScheme.error,
            style = MaterialTheme.typography.bodySmall)
    }
    if (state.loading) LinearProgressIndicator(Modifier.fillMaxWidth())
}

@Composable
fun GradesScreen(state: PcOverviewState, vm: StudyInboxAndroidViewModel) {
    var editing by rememberSaveable { mutableStateOf(false) }
    val payload = state.snapshot?.payload ?: return
    val summary = payload.obj("academic_summary")?.obj("summary")
    val credits = payload.obj("innovation_credits")
    val grades = payload.rows("grades").filter { (it.text("source") ?: "jw") == "jw" }
        .filter { editing || !it.flag("ignored") }
    LazyColumn(contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        item {
            OverviewCard {
                Text("教务官方 · 平均学分绩点", style = MaterialTheme.typography.titleMedium)
                Text(summary?.text("gpa") ?: "—", style = MaterialTheme.typography.displaySmall)
                val earned = summary?.text("earned_credits")
                val required = summary?.text("required_credits")
                Text("已获学分 / 要求学分    ${earned ?: "—"} / ${required ?: "—"}")
                val max = required?.toFloatOrNull()
                val got = earned?.toFloatOrNull()
                if (got != null && got.isFinite() && max != null && max.isFinite() && max > 0) {
                    LinearProgressIndicator(progress = { (got / max).coerceIn(0f, 1f) }, modifier = Modifier.fillMaxWidth())
                }
                summary?.text("scope")?.let { Text(it) }
                summary?.text("fetched_at")?.let { Text(it.replace('T', ' '), style = MaterialTheme.typography.bodySmall) }
            }
        }
        item {
            OverviewCard {
                Text("创新创业 / 二课学分", style = MaterialTheme.typography.titleMedium)
                val notice = when (credits?.text("status")) {
                    "needs_reauth" -> "教务登录已失效，请重新登录后同步"
                    "needs_vpn" -> "无法连接教务，请接入校园网或零信任后同步"
                    "error" -> "暂时无法读取教务二课学分"
                    else -> null
                }
                notice?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                val rows = credits?.rows("items").orEmpty()
                if (rows.isEmpty()) Text("教务暂无创新创业 / 二课学分记录")
                rows.forEach { row ->
                    Text(row.shown("category"), style = MaterialTheme.typography.titleSmall)
                    Text("要求 ${row.shown("required")} · 有效 ${row.shown("earned")} · 退回 ${row.shown("returned")}")
                }
                credits?.text("fetched_at")?.let { Text(it.replace('T', ' '), style = MaterialTheme.typography.bodySmall) }
            }
        }
        item {
            TextButton(onClick = { editing = !editing }) { Text(if (editing) "完成" else "编辑") }
            if (grades.isEmpty()) Text("教务暂未公布可显示的课程成绩")
        }
        items(grades) { grade ->
            val ignored = grade.flag("ignored")
            val course = grade.text("course").orEmpty()
            OverviewCard(Modifier.alpha(if (ignored) 0.55f else 1f)) {
                Text(grade.shown("course"), style = MaterialTheme.typography.titleMedium)
                val maximum = grade.text("max_score")?.takeIf { (it.toDoubleOrNull() ?: 0.0) > 0 }
                Text("成绩 ${grade.shown("score")}" + (maximum?.let { " / $it" } ?: ""),
                    style = MaterialTheme.typography.headlineSmall)
                Text("绩点 ${grade.shown("gpa")} · 学分绩点 ${grade.shown("gpa_credit")} · 学分 ${grade.shown("credit")}")
                if (editing) {
                    TextButton(
                        onClick = { vm.overviewAction(write = { grade(course, ignored) }) },
                        enabled = state.online && !state.loading && course.isNotBlank(),
                    ) { Text(if (ignored) "恢复" else "忽略") }
                }
            }
        }
    }
}

@Composable
fun OnlineCoursesScreen(
    courses: List<JsonObject>,
    localCourses: List<StudyTask>,
    localCard: @Composable (StudyTask) -> Unit,
) {
    LazyColumn(contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        if (courses.isEmpty() && localCourses.isEmpty()) item { Text("暂无网课进度") }
        items(localCourses, key = { it.id }) { localCard(it) }
        items(courses) { course ->
            val context = LocalContext.current
            var expanded by rememberSaveable(course.text("source"), course.text("id"), course.text("name")) { mutableStateOf(false) }
            val chapters = course.rows("chapters")
            val total = (course.text("items_total")?.toIntOrNull() ?: 0).coerceAtLeast(0)
            val done = (course.text("items_done")?.toIntOrNull() ?: 0).coerceIn(0, total)
            OverviewCard {
                Text(course.shown("name"), style = MaterialTheme.typography.titleMedium)
                course.text("source")?.let { Text(sourceLabel(it)) }
                Text("已完成 $done/$total · ${course.text("chapter_count") ?: chapters.size} 章")
                if (total > 0) {
                    LinearProgressIndicator(progress = { done.toFloat() / total }, modifier = Modifier.fillMaxWidth())
                }
                val next = course.obj("next")
                if (next != null) {
                    val kind = if (next.text("kind") == "quiz") "测验" else "视频"
                    val chapter = next.text("chapter_no")?.let { "第 ${it} 章 · " }.orEmpty()
                    Text("下一项 · $chapter$kind · ${next.text("title") ?: next.shown("section_title")}")
                } else if (total > 0 && done == total) Text("全部视频与章节测验已完成")
                for (todo in course.rows("todos")) Text("待办 · ${todo.shown("title")}")
                val url = course.text("open_url")?.takeIf { it.startsWith("https://") || it.startsWith("http://") }
                if (url != null || chapters.isNotEmpty()) {
                    Row {
                        if (url != null) TextButton(onClick = { openLink(context, url) }) { Text("打开网课") }
                        if (chapters.isNotEmpty()) TextButton(onClick = { expanded = !expanded }) {
                            Text(if (expanded) "收起章节" else "查看章节")
                        }
                    }
                }
                if (expanded) for (chapter in chapters) {
                    Text("第 ${chapter.shown("no")} 章 · ${chapter.shown("title")}", style = MaterialTheme.typography.titleSmall)
                    for (entry in chapter.rows("items")) {
                        val status = when (entry.text("status")) {
                            "done" -> "已完成"
                            "todo" -> "待完成"
                            else -> "状态未知"
                        }
                        Text("$status · ${entry.shown("title")}", style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
        }
    }
}

@Composable
fun ScheduleScreen(state: PcOverviewState, vm: StudyInboxAndroidViewModel, export: () -> Unit, canExport: Boolean, importPdf: () -> Unit) {
    val today = LocalDate.now(BeijingTime.ZONE)
    val thisMonday = weekMonday(today)
    var selected by rememberSaveable { mutableStateOf(thisMonday.toString()) }
    val monday = LocalDate.parse(selected)
    val overview = state.snapshot
    val canEdit = state.online && !state.loading
    val draftJson by vm.scheduleDraft.collectAsStateWithLifecycle()
    val draft = remember(draftJson) { draftJson?.let { Json.parseToJsonElement(it) as JsonObject } }
    val blocks = remember(overview, monday) { overview?.weekBlocks(monday).orEmpty() }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp), horizontalArrangement = Arrangement.SpaceBetween) {
            TextButton(onClick = { selected = monday.minusWeeks(1).toString() }) { Text("上周") }
            TextButton(onClick = { selected = thisMonday.toString() }) { Text("回本周") }
            TextButton(onClick = { selected = monday.plusWeeks(1).toString() }) { Text("下周") }
        }
        Text(
            "$monday — ${monday.plusDays(6)}" +
                (overview?.termWeek(monday)?.takeIf { it > 0 }?.let { " · 第 ${it} 周" } ?: ""),
            Modifier.padding(horizontal = 16.dp), style = MaterialTheme.typography.titleSmall,
        )
        Row(Modifier.padding(horizontal = 8.dp)) {
            TextButton(onClick = { vm.editSchedule(buildJsonObject {
                val date = if (monday == thisMonday) today else monday
                put("start_at", "${date}T09:00")
                put("end_at", "${date}T10:00")
            }) }, enabled = canEdit) { Text("新建日程") }
            Button(onClick = importPdf, enabled = !state.loading, shape = MaterialTheme.shapes.small) { Text("导入日程表") }
            var more by remember { mutableStateOf(false) }
            Box {
                IconButton(onClick = { more = true }) {
                    Icon(Icons.Filled.MoreVert, contentDescription = "更多日程操作")
                }
                DropdownMenu(expanded = more, onDismissRequest = { more = false }) {
                    DropdownMenuItem(text = { Text("导出日程") }, enabled = canExport, onClick = {
                        more = false
                        export()
                    })
                }
            }
        }
        if (overview != null) {
            if (blocks.isEmpty()) Text("本周暂无课程、日程或固定时间考试", Modifier.padding(horizontal = 16.dp))
            WeekGrid(monday, blocks) { block ->
                if (block.kind == "schedule") vm.editSchedule(block.row)
            }
            val weekSchedule = overview.schedule.filter { row ->
                val from = scheduleDateTime(row.text("start_at"))?.toLocalDate()
                val until = scheduleDateTime(row.text("end_at"))?.minusNanos(1)?.toLocalDate()
                from != null && until != null && from <= monday.plusDays(6) && until >= monday
            }.sortedBy { it.text("start_at") }
            if (weekSchedule.isNotEmpty()) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text("本周日程", style = MaterialTheme.typography.titleMedium)
                    weekSchedule.forEach { row ->
                        TextButton(onClick = { vm.editSchedule(row) }) {
                            Text("${row.shown("title")} · ${row.shown("start_at").replace('T', ' ')}")
                        }
                    }
                }
            }
        }
    }
    draft?.let { row ->
        key(draftJson) {
            ScheduleEditor(row, canEdit, state.loading, state.error, close = { vm.editSchedule(null) }, save = { id, fields ->
                vm.overviewAction(write = { saveSchedule(id, fields) }) { ok -> if (ok) vm.editSchedule(null) }
            }, remove = { id ->
                vm.overviewAction(write = { deleteSchedule(id) }) { ok -> if (ok) vm.editSchedule(null) }
            })
        }
    }
}

private data class PlacedBlock(val block: WeekBlock, val lane: Int)

@Composable
private fun WeekGrid(monday: LocalDate, blocks: List<WeekBlock>, onOpen: (WeekBlock) -> Unit) {
    val weekdays = listOf("一", "二", "三", "四", "五", "六", "日")
    val lanes = remember(blocks) {
        (0..6).map { day ->
            val ends = mutableListOf<Int>()
            blocks.filter { it.day == day }.sortedBy { it.start }.map { block ->
                val lane = ends.indexOfFirst { it <= block.start }.takeIf { it >= 0 } ?: ends.size
                if (lane == ends.size) ends += block.end else ends[lane] = block.end
                PlacedBlock(block, lane)
            }
        }
    }
    val hourHeight = 64.dp
    val firstHour = minOf(6, (blocks.minOfOrNull { it.start } ?: 360) / 60)
    val hours = 24 - firstHour
    val gridHeight = hourHeight * hours
    val laneWidth = 112.dp
    val line = MaterialTheme.colorScheme.outlineVariant
    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(8.dp)) {
        Column(Modifier.width(48.dp)) {
            Spacer(Modifier.height(40.dp))
            Box(Modifier.height(gridHeight + 18.dp)) {
                for (hour in firstHour..24) {
                    Text("${hour.toString().padStart(2, '0')}:00",
                        Modifier.offset(y = hourHeight * (hour - firstHour)), style = MaterialTheme.typography.labelSmall)
                }
            }
        }
        lanes.forEachIndexed { day, entries ->
            val width = laneWidth * ((entries.maxOfOrNull { it.lane } ?: 0) + 1)
            Column(Modifier.width(width)) {
                val date = monday.plusDays(day.toLong())
                Text("周${weekdays[day]} · ${date.monthValue}/${date.dayOfMonth}",
                    Modifier.height(40.dp).padding(4.dp), style = MaterialTheme.typography.labelLarge)
                Box(Modifier.width(width).height(gridHeight).clip(RoundedCornerShape(2.dp))) {
                    Canvas(Modifier.matchParentSize()) {
                        for (hour in 0..hours) {
                            val y = hour * size.height / hours
                            drawLine(line, Offset(0f, y), Offset(size.width, y))
                        }
                        drawLine(line, Offset(0f, 0f), Offset(0f, size.height))
                    }
                    entries.forEach { (block, lane) ->
                        val colors = MaterialTheme.colorScheme
                        val (background, foreground) = when (block.kind) {
                            "exam" -> colors.errorContainer to colors.onErrorContainer
                            "schedule" -> colors.tertiaryContainer to colors.onTertiaryContainer
                            else -> colors.secondaryContainer to colors.onSecondaryContainer
                        }
                        val shape = RoundedCornerShape(6.dp)
                        val note = block.row.text("note")
                        Column(Modifier
                            .offset(x = laneWidth * lane + 2.dp, y = hourHeight * ((block.start - firstHour * 60) / 60f))
                            .width(laneWidth - 4.dp)
                            .height(hourHeight * ((block.end - block.start) / 60f))
                            .clip(shape)
                            .background(background)
                            .then(if (block.kind == "schedule") Modifier.clickable { onOpen(block) } else Modifier)
                            .padding(horizontal = 4.dp, vertical = 1.dp)) {
                            val title = if (block.kind == "course") block.row.shown("name") else block.row.shown("title")
                            Text(if (block.kind == "exam") "考试 · $title" else title, color = foreground,
                                maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.labelMedium)
                            if (note != null) Text(note, color = foreground, maxLines = 1, overflow = TextOverflow.Ellipsis,
                                style = MaterialTheme.typography.labelSmall)
                            val place = block.row.text(if (block.kind == "course") "room" else "location")
                            if (place != null) Text(place, color = foreground, maxLines = 1, overflow = TextOverflow.Ellipsis,
                                style = MaterialTheme.typography.labelSmall)
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun ScheduleEditor(
    row: JsonObject, canEdit: Boolean, loading: Boolean, remoteError: String?, close: () -> Unit,
    save: (Int?, JsonObject) -> Unit, remove: (Int) -> Unit,
) {
    val id = row.text("id")?.toIntOrNull()
    var title by rememberSaveable { mutableStateOf(row.text("title").orEmpty()) }
    var start by rememberSaveable { mutableStateOf(row.text("start_at").orEmpty()) }
    var end by rememberSaveable { mutableStateOf(row.text("end_at").orEmpty()) }
    var location by rememberSaveable { mutableStateOf(row.text("location").orEmpty()) }
    var note by rememberSaveable { mutableStateOf(row.text("note").orEmpty()) }
    var deleting by rememberSaveable { mutableStateOf(false) }
    var error by rememberSaveable { mutableStateOf<String?>(null) }
    AlertDialog(
        onDismissRequest = { if (!loading) close() },
        title = { Text(if (deleting) "删除这条日程？" else if (id == null) "新建日程" else "日程详情") },
        text = {
            if (deleting) {
                Column {
                    Text(title)
                    remoteError?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                }
            } else Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                OutlinedTextField(title, { title = it }, label = { Text("标题") }, readOnly = !canEdit, singleLine = true)
                OutlinedTextField(start, { start = it }, label = { Text("开始 · YYYY-MM-DD HH:mm") }, readOnly = !canEdit, singleLine = true)
                OutlinedTextField(end, { end = it }, label = { Text("结束 · YYYY-MM-DD HH:mm") }, readOnly = !canEdit, singleLine = true)
                OutlinedTextField(location, { location = it }, label = { Text("地点") }, readOnly = !canEdit, singleLine = true)
                OutlinedTextField(note, { note = it }, label = { Text("备注") }, readOnly = !canEdit, maxLines = 3)
                if (!canEdit && !loading) Text("请连接电脑并刷新后编辑")
                (error ?: remoteError)?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                if (id != null) TextButton(onClick = { deleting = true }, enabled = canEdit) { Text("删除日程") }
            }
        },
        confirmButton = {
            TextButton(enabled = canEdit, onClick = {
                if (deleting && id != null) remove(id)
                else {
                    val from = TaskRules.normalizeDue(start)
                    val until = TaskRules.normalizeDue(end)
                    if (title.isBlank() || from == null || until == null || until <= from) {
                        error = "请输入标题与有效时间，结束须晚于开始"
                    } else {
                        error = null
                        save(id, buildJsonObject {
                            put("title", title.trim())
                            put("start_at", from)
                            put("end_at", until)
                            put("location", location.trim())
                            put("note", note.trim())
                        })
                    }
                }
            }) { Text(if (deleting) "确认删除" else "保存") }
        },
        dismissButton = {
            TextButton(onClick = { if (deleting) deleting = false else close() }, enabled = !loading) { Text("关闭") }
        },
    )
}

@Composable
private fun OverviewCard(modifier: Modifier = Modifier, content: @Composable ColumnScope.() -> Unit) {
    ElevatedCard(modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp), content = content)
    }
}

private fun JsonObject.shown(key: String): String = text(key) ?: "—"
