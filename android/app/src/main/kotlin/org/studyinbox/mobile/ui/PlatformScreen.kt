package org.studyinbox.mobile.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Button
import androidx.compose.material3.ElevatedCard
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import org.studyinbox.mobile.core.AppState
import org.studyinbox.mobile.core.Connection
import org.studyinbox.mobile.core.LoadPhase
import org.studyinbox.mobile.core.PlatformAdapter
import org.studyinbox.mobile.core.sourceLabel
import org.studyinbox.mobile.core.syncStatusText

@Composable
fun PlatformScreen(
    state: AppState,
    onSync: (String) -> Unit,
    onSyncAll: () -> Unit,
    onRetry: () -> Unit,
) {
    if (state.baseUrl.isBlank()) {
        MessagePane(title = "还没有服务地址", body = "先在设置里填好电脑地址，再查看平台是否已登录。")
        return
    }
    if (state.adaptersPhase == LoadPhase.Failed && state.adapters.isEmpty()) {
        MessagePane(
            title = "没有读到平台状态",
            body = "请确认电脑上的服务已经启动。演示模式不会返回平台列表。",
            action = "重试",
            onAction = onRetry,
        )
        return
    }
    val now = System.currentTimeMillis()
    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            val unfinished = state.tasks.count { it.status != "done" }
            val exams = state.tasks.count { it.type == "exam" && it.status != "done" }
            Text("收件箱里还有 $unfinished 条未完成，其中考试 $exams 条。", style = MaterialTheme.typography.bodyLarge)
            val overview = state.overview
            Text(
                "成绩 ${countText(overview?.grades)} · 网课 ${countText(overview?.onlineCourses)} · 课表 ${countText(overview?.timetableEntries)}",
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            if (state.connection is Connection.Online && (state.connection as Connection.Online).report.demo) {
                Text("当前是演示服务，不会连接真实学习平台。", color = MaterialTheme.colorScheme.primary)
            }
        }
        item {
            Button(onClick = onSyncAll, enabled = !state.busy, modifier = Modifier.fillMaxWidth()) {
                Text(if (state.sync?.running == true) "正在同步" else "全部同步")
            }
            Text(
                "同步会让电脑去拉取已登录平台的新事务。登录仍在电脑上完成。",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(top = 6.dp),
            )
        }
        state.sync?.let { progress ->
            item {
                Text(progress.headline, style = MaterialTheme.typography.titleSmall)
                progress.lines.forEach { Text(it) }
            }
        }
        if (state.adaptersPhase == LoadPhase.Loading && state.adapters.isEmpty()) {
            item { Text("正在读取平台状态…") }
        }
        if (state.adapters.isEmpty() && state.adaptersPhase == LoadPhase.Ready) {
            item {
                Text("当前没有平台列表。演示模式不连接平台；普通模式请确认服务已启动。")
            }
        }
        items(state.adapters, key = { it.platform }) { adapter ->
            AdapterCard(adapter, now, !state.busy, onSync)
        }
    }
}

@Composable
private fun AdapterCard(
    adapter: PlatformAdapter,
    now: Long,
    enabled: Boolean,
    onSync: (String) -> Unit,
) {
    ElevatedCard(modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(adapter.label.ifBlank { sourceLabel(adapter.platform) }, style = MaterialTheme.typography.titleMedium)
            Text(syncStatusText(adapter, now), style = MaterialTheme.typography.bodyMedium)
            Row {
                OutlinedButton(
                    onClick = { onSync(adapter.platform) },
                    enabled = enabled && adapter.loggedIn,
                ) { Text(if (adapter.loggedIn) "同步这个平台" else "未登录") }
            }
            if (!adapter.loggedIn) {
                Text("请先在电脑上点这个平台的「登录」。", style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}

private fun countText(value: Int?): String = value?.toString() ?: "—"
