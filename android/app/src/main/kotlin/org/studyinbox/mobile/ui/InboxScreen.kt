package org.studyinbox.mobile.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.*
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import org.studyinbox.mobile.PcOverviewState
import org.studyinbox.mobile.core.*
import org.studyinbox.mobile.ui.theme.StudyGreen
import org.studyinbox.mobile.ui.theme.StudyOrange

private val courseColors = listOf(Color(0xFF883ACB), Color(0xFF006BCC), Color(0xFF287F57), Color(0xFFB64D27))

private enum class LearningTab(val label: String) { HOMEWORK("作业"), EXAMS("考试"), ONLINE("网课") }
private enum class LearningFilter(val label: String) { ALL("全部"), OPEN("未完成"), WEEK("7天内") }

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun LearningScreen(
    state: AppState,
    overview: PcOverviewState,
    onRefreshData: () -> Unit,
    onIgnore: (String) -> Unit,
    onOpen: (String) -> Unit,
    onRefresh: () -> Unit,
    onSettings: () -> Unit,
) {
    var tab by rememberSaveable { mutableStateOf(LearningTab.HOMEWORK) }
    var filter by rememberSaveable { mutableStateOf(LearningFilter.OPEN) }
    var showDone by rememberSaveable { mutableStateOf(false) }
    var showExpired by rememberSaveable { mutableStateOf(false) }
    var source by rememberSaveable { mutableStateOf<String?>(null) }
    var now by remember { mutableLongStateOf(System.currentTimeMillis()) }
    LaunchedEffect(state.baseUrl, state.agentToken) { onRefreshData() }
    LaunchedEffect(Unit) {
        while (true) {
            delay(60_000)
            now = System.currentTimeMillis()
        }
    }
    val homework = state.tasks.filter { it.type == "homework" || it.type == "notice" }
        .filter { showExpired || !BeijingTime.isExpiredHomework(it, now) }
    val exams = state.tasks.filter { it.type == "exam" }
    val online = overview.snapshot?.payload?.obj("online_courses")?.rows("courses").orEmpty()
    val onlineNames = online.map { it.text("source") to it.text("name") }.toSet()
    val localCourses = state.tasks.filter {
        it.type == "course" && (it.source to (it.course ?: it.title)) !in onlineNames
    }
    val onlineCount = online.size + localCourses.size
    val counts = listOf(homework.count { showDone || it.status != "done" },
        exams.count { !examEnded(it, now) }, onlineCount)
    val group = if (tab == LearningTab.EXAMS) exams else homework
    val active = group.filter { source == null || it.source == source }
    val done: (StudyTask) -> Boolean = { if (tab == LearningTab.EXAMS) examEnded(it, now) else it.status == "done" }
    val week: (StudyTask) -> Boolean = { task ->
        val time = if (tab == LearningTab.EXAMS) BeijingTime.parse(task.startAt) ?: BeijingTime.parse(task.dueAt)
            else BeijingTime.parse(task.dueAt)
        time != null && time < BeijingTime.laterBound(now)
    }
    val visible = active.filter {
        when (filter) {
            LearningFilter.ALL -> showDone || !done(it)
            LearningFilter.OPEN -> !done(it)
            LearningFilter.WEEK -> week(it) && (!done(it) || (showDone && tab != LearningTab.EXAMS))
        }
    }.sortedBy { BeijingTime.parse(if (tab == LearningTab.EXAMS) it.startAt ?: it.dueAt else it.dueAt) ?: Long.MAX_VALUE }
    Column(Modifier.fillMaxSize()) {
        Column(Modifier.padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Segments(LearningTab.entries.mapIndexed { index, value -> value.label + " " + counts[index] }, tab.ordinal) {
                tab = LearningTab.entries[it]
                source = null
                if (tab == LearningTab.ONLINE) onRefreshData()
            }
            SyncLine(state, now)
        }
        if (tab == LearningTab.ONLINE) {
            OverviewHeader(overview, onRefreshData, state.baseUrl.isNotBlank())
            OnlineCoursesScreen(online, localCourses) { task ->
                TaskCard(task, now, !state.busy, { onOpen(task.id) }, { onIgnore(task.id) })
            }
        } else {
            PullToRefreshBox(isRefreshing = state.refreshing, onRefresh = onRefresh, modifier = Modifier.fillMaxSize()) {
                LazyColumn(contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    item {
                        Segments(LearningFilter.entries.map { it.label }, filter.ordinal) { filter = LearningFilter.entries[it] }
                        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                            Text("显示已完成 (" + active.count(done) + ")", Modifier.weight(1f),
                                style = MaterialTheme.typography.bodyMedium)
                            Switch(checked = showDone, onCheckedChange = {
                                showDone = it
                                if (it && filter == LearningFilter.OPEN) filter = LearningFilter.ALL
                            })
                        }
                        val sources = sourcesIn(group)
                        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            if (sources.size > 1 || source != null) {
                                FilterChip(source == null, { source = null }, { Text("全部平台") })
                                sources.forEach { name ->
                                    FilterChip(source == name, { source = name }, { Text(sourceLabel(name)) })
                                }
                            }
                            if (tab == LearningTab.HOMEWORK && (showExpired || state.tasks.any {
                                    it.type in setOf("homework", "notice") && BeijingTime.isExpiredHomework(it, now)
                                })) {
                                FilterChip(showExpired, { showExpired = !showExpired }, { Text("显示已过期") })
                            }
                        }
                    }
                    if (visible.isEmpty()) item {
                        val needsLogin = state.adapters.none { it.loggedIn }
                        MessagePane(
                            title = if (state.tasksPhase == LoadPhase.Loading) "正在读取学习任务…" else "这里暂无" + tab.label,
                            body = state.listError ?: if (needsLogin) "登录平台后即可同步。" else "",
                            action = if (needsLogin) "去设置" else null,
                            onAction = onSettings,
                            fill = false,
                        )
                    }
                    items(visible, key = { it.id }) { task ->
                        TaskCard(task, now, !state.busy, { onOpen(task.id) }, { onIgnore(task.id) })
                    }
                }
            }
        }
    }
}

@Composable
private fun Segments(labels: List<String>, selected: Int, select: (Int) -> Unit) {
    Row(Modifier.fillMaxWidth().clip(CircleShape).background(MaterialTheme.colorScheme.surfaceVariant)
        .padding(3.dp).selectableGroup()) {
        labels.forEachIndexed { index, label ->
            val active = selected == index
            Box(Modifier.weight(1f).clip(CircleShape)
                .background(if (active) MaterialTheme.colorScheme.surface else Color.Transparent)
                .selectable(active, role = Role.Tab, onClick = { select(index) })
                .padding(vertical = 9.dp), contentAlignment = Alignment.Center) {
                Text(label, style = MaterialTheme.typography.labelLarge,
                    color = if (active) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface)
            }
        }
    }
}

@Composable
private fun SyncLine(state: AppState, now: Long) {
    var expanded by rememberSaveable { mutableStateOf(false) }
    val last = state.adapters.mapNotNull { it.sync?.lastSuccessAt }.maxByOrNull { BeijingTime.parse(it) ?: 0 }
    val failures = state.adapters.filter { it.sync?.state in setOf("error", "needs_reauth", "needs_vpn") }
    val progress = state.sync
    val lastLabel = syncedAgo(last, now)
    Text(when {
        progress?.running == true -> progress.headline
        lastLabel != null -> "已同步 · 最后同步 $lastLabel"
        else -> "尚未同步"
    }, color = if (lastLabel != null && progress?.running != true) StudyGreen else MaterialTheme.colorScheme.onSurfaceVariant,
        style = MaterialTheme.typography.bodySmall)
    if (failures.isNotEmpty() || !progress?.lines.isNullOrEmpty()) {
        TextButton(onClick = { expanded = !expanded }) {
            Text(if (expanded) "收起同步结果" else if (failures.isNotEmpty()) "有平台同步失败 · 展开查看" else "查看同步结果")
        }
        if (expanded) {
            if (!progress?.lines.isNullOrEmpty()) progress?.lines?.forEach { Text(it, style = MaterialTheme.typography.bodySmall) }
            else failures.forEach {
                Text(it.label + " · " + syncStatusText(it, now), style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}

private fun examEnded(task: StudyTask, now: Long): Boolean {
    if (task.status == "done") return true
    val start = BeijingTime.parse(task.startAt)
    val due = BeijingTime.parse(task.dueAt)
    val end = when {
        start == null -> due
        due != null && due > start -> due
        else -> BeijingTime.laterBound(start) - 7 * BeijingTime.DAY
    }
    return end != null && now >= end
}

@Composable
private fun TaskCard(task: StudyTask, now: Long, enabled: Boolean, details: () -> Unit, ignore: () -> Unit) {
    val context = LocalContext.current
    val url = task.url?.takeIf { task.urlKind != "none" && (it.startsWith("https://") || it.startsWith("http://")) }
    val course = task.course?.takeIf { it.isNotBlank() } ?: "未分课程"
    val color = courseColors[Math.floorMod(course.hashCode(), courseColors.size)]
    ElevatedCard(Modifier.fillMaxWidth()) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 12.dp),
            verticalArrangement = Arrangement.spacedBy(5.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                Box(Modifier.size(7.dp).background(color, CircleShape))
                Text(course, Modifier.weight(1f, fill = false), color = color,
                    style = MaterialTheme.typography.labelMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Surface(color = MaterialTheme.colorScheme.primaryContainer, shape = CircleShape) {
                    Text(typeLabel(task.type), Modifier.padding(horizontal = 8.dp, vertical = 3.dp),
                        color = MaterialTheme.colorScheme.onPrimaryContainer, style = MaterialTheme.typography.labelSmall)
                }
                Text(sourceLabel(task.source), style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1)
            }
            Text(task.title, style = MaterialTheme.typography.titleMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
            val time = if (task.type == "exam") {
                val initial = task.startAt ?: task.dueAt
                when {
                    initial == null -> "时间未公布"
                    task.startAt != null && task.dueAt != null -> clockText(initial) + " – " + clockText(task.dueAt)
                    else -> clockText(initial)
                } + if (examEnded(task, now)) " · 已结束" else ""
            } else if (task.type == "course") null else dueText(task, now)
            val due = BeijingTime.parse(task.dueAt)
            val colorForTime = when {
                task.status == "done" -> StudyGreen
                due != null && due < now && task.type != "exam" -> MaterialTheme.colorScheme.error
                due != null && due in now..(now + BeijingTime.DAY) -> StudyOrange
                else -> MaterialTheme.colorScheme.onSurfaceVariant
            }
            if (time != null) Text(time + if (task.status == "done" && task.type != "exam") " · 已完成" else "",
                style = MaterialTheme.typography.bodySmall, color = colorForTime)
            Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                if (url != null) TextButton(onClick = { openLink(context, url) }) { Text(if (task.type == "course") "打开网课" else "打开" + typeLabel(task.type)) }
                TextButton(onClick = details) { Text("详情") }
                FilledTonalButton(onClick = ignore, enabled = enabled, shape = MaterialTheme.shapes.small,
                    colors = ButtonDefaults.filledTonalButtonColors(containerColor = MaterialTheme.colorScheme.surfaceVariant)) {
                    Text("忽略")
                }
            }
        }
    }
}
