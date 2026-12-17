package org.studyinbox.mobile.ui

import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.ElevatedCard
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import org.studyinbox.mobile.core.AppState
import org.studyinbox.mobile.core.Connection
import org.studyinbox.mobile.core.LoadPhase
import org.studyinbox.mobile.core.StatusFilter
import org.studyinbox.mobile.core.StudyTask
import org.studyinbox.mobile.core.TaskQuery
import org.studyinbox.mobile.core.TypeFilter
import org.studyinbox.mobile.core.dueText
import org.studyinbox.mobile.core.sourceLabel
import org.studyinbox.mobile.core.sourcesIn
import org.studyinbox.mobile.core.statusFilterLabel
import org.studyinbox.mobile.core.statusLabel
import org.studyinbox.mobile.core.syncedAgo
import org.studyinbox.mobile.core.typeFilterLabel
import org.studyinbox.mobile.core.typeLabel

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun InboxScreen(
    state: AppState,
    onQuery: (TaskQuery) -> Unit,
    onOpen: (String) -> Unit,
    onRefresh: () -> Unit,
    onSettings: () -> Unit,
) {
    var now by remember { mutableLongStateOf(System.currentTimeMillis()) }
    LaunchedEffect(Unit) {
        while (true) {
            delay(60_000)
            now = System.currentTimeMillis()
        }
    }
    PullToRefreshBox(
        isRefreshing = state.refreshing,
        onRefresh = onRefresh,
        modifier = Modifier.fillMaxSize(),
    ) {
        when {
            state.connection is Connection.NeedsSetup -> MessagePane(
                title = "先连上电脑上的收件箱",
                body = "在设置里填写电脑显示的地址，例如 http://192.168.1.8:8789。手机和电脑需要在同一个网络。",
                action = "去设置",
                onAction = onSettings,
            )
            state.connection is Connection.Checking && state.tasks.isEmpty() -> MessagePane(
                title = "正在连接",
                body = "正在检查 ${state.baseUrl} 是否可用。",
            )
            state.connection is Connection.Offline && state.tasks.isEmpty() -> MessagePane(
                title = "暂时连不上服务",
                body = (state.connection as Connection.Offline).message,
                action = "检查设置",
                onAction = onSettings,
            )
            state.tasksPhase == LoadPhase.Loading && state.tasks.isEmpty() -> MessagePane(
                title = "正在读取收件箱",
                body = "稍等一下，正在向电脑拉取学习事务。",
            )
            state.tasksPhase == LoadPhase.Failed && state.tasks.isEmpty() -> MessagePane(
                title = "没有读到事务",
                body = state.listError ?: "请下拉刷新，或检查服务是否已用 start.cmd lan 启动。",
                action = "重试",
                onAction = onRefresh,
            )
            else -> TaskList(state, now, onQuery, onOpen)
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun TaskList(
    state: AppState,
    now: Long,
    onQuery: (TaskQuery) -> Unit,
    onOpen: (String) -> Unit,
) {
    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            val latest = state.tasks.mapNotNull { syncedAgo(it.lastSyncedAt, now) }.firstOrNull()
            Text(
                "显示 ${state.visible.size} 条" + (latest?.let { " · 最近同步 $it" } ?: ""),
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            if (state.connection is Connection.Offline) {
                Text(
                    (state.connection as Connection.Offline).message,
                    color = MaterialTheme.colorScheme.error,
                    style = MaterialTheme.typography.bodyMedium,
                )
            }
            state.sync?.let { progress ->
                Spacer(Modifier.height(8.dp))
                Text(progress.headline, style = MaterialTheme.typography.titleSmall)
                progress.lines.forEach { line ->
                    Text(line, style = MaterialTheme.typography.bodyMedium)
                }
            }
        }
        item { FilterBlock(state, onQuery) }
        if (state.visible.isEmpty()) {
            item {
                MessagePane(
                    title = if (state.tasks.isEmpty()) "还没有学习事务" else "这个筛选下没有事务",
                    body = if (state.tasks.isEmpty()) {
                        "在电脑上登录学习通、易班优课、雨课堂、教务或中国大学 MOOC，然后点右上角同步。"
                    } else {
                        "可以改成「全部」，或打开「显示已过期」。"
                    },
                    action = if (state.tasks.isEmpty()) null else "清除筛选",
                    onAction = { onQuery(TaskQuery(status = StatusFilter.ALL, showExpired = true)) },
                    fill = false,
                )
            }
        } else {
            items(state.visible, key = { it.id }) { task ->
                TaskCard(task, now) { onOpen(task.id) }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun FilterBlock(state: AppState, onQuery: (TaskQuery) -> Unit) {
    val query = state.query
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        ChipRow {
            StatusFilter.entries.forEach { filter ->
                FilterChip(
                    selected = query.status == filter,
                    onClick = { onQuery(query.copy(status = filter)) },
                    label = { Text(statusFilterLabel(filter)) },
                )
            }
        }
        ChipRow {
            TypeFilter.entries.forEach { filter ->
                FilterChip(
                    selected = query.type == filter,
                    onClick = { onQuery(query.copy(type = filter)) },
                    label = { Text(typeFilterLabel(filter)) },
                )
            }
            FilterChip(
                selected = query.showExpired,
                onClick = { onQuery(query.copy(showExpired = !query.showExpired)) },
                label = { Text(if (query.showExpired) "已显示过期" else "显示已过期") },
            )
        }
        val sources = sourcesIn(state.tasks)
        if (sources.isNotEmpty()) {
            ChipRow {
                FilterChip(
                    selected = query.source == null,
                    onClick = { onQuery(query.copy(source = null)) },
                    label = { Text("全部平台") },
                )
                sources.forEach { source ->
                    FilterChip(
                        selected = query.source == source,
                        onClick = { onQuery(query.copy(source = source)) },
                        label = { Text(sourceLabel(source)) },
                    )
                }
            }
        }
    }
}

@Composable
private fun ChipRow(content: @Composable () -> Unit) {
    Row(
        modifier = Modifier.horizontalScroll(rememberScrollState()),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
        content = { content() },
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun TaskCard(task: StudyTask, now: Long, onOpen: () -> Unit) {
    ElevatedCard(onClick = onOpen, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row {
                Badge(typeLabel(task.type))
                Spacer(Modifier.width(8.dp))
                Badge(statusLabel(task.status))
            }
            Text(task.title, style = MaterialTheme.typography.titleMedium)
            Text(
                listOfNotNull(task.course?.takeIf { it.isNotBlank() }, sourceLabel(task.source)).joinToString(" · "),
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Text(dueText(task, now), style = MaterialTheme.typography.bodyMedium)
        }
    }
}

@Composable
private fun Badge(text: String) {
    Surface(color = MaterialTheme.colorScheme.primaryContainer, shape = MaterialTheme.shapes.small) {
        Text(
            text,
            modifier = Modifier.padding(horizontal = 8.dp, vertical = 2.dp),
            style = MaterialTheme.typography.labelMedium,
            color = MaterialTheme.colorScheme.onPrimaryContainer,
        )
    }
}
