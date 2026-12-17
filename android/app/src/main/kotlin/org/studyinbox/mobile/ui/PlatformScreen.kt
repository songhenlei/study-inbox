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
import org.studyinbox.mobile.core.LoadPhase
import org.studyinbox.mobile.core.PlatformAdapter
import org.studyinbox.mobile.core.sourceLabel
import org.studyinbox.mobile.core.syncStatusText

@Composable
fun PlatformScreen(
    state: AppState,
    onSync: (String) -> Unit,
    onSyncAll: () -> Unit,
    onLogin: (String) -> Unit,
    onClear: (String) -> Unit,
    onRetry: () -> Unit,
) {
    if (state.adaptersPhase == LoadPhase.Failed && state.adapters.isEmpty()) {
        MessagePane(
            title = "没有读到平台状态",
            body = "本地平台列表还没准备好。",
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
            Text(
                "成绩、网课进度和课表可从「总览」查看电脑缓存。",
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        item {
            Button(onClick = onSyncAll, enabled = !state.busy, modifier = Modifier.fillMaxWidth()) {
                Text(if (state.sync?.running == true) "正在同步" else "同步已登录的平台")
            }
            Text(
                "同步会用这台手机自己的登录去读取作业、考试和通知，并写入手机本地库。配置了电脑地址后，再把结果推到电脑。",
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
        items(state.adapters, key = { it.platform }) { adapter ->
            AdapterCard(adapter, now, !state.busy, onSync, onLogin, onClear)
        }
    }
}

@Composable
private fun AdapterCard(
    adapter: PlatformAdapter,
    now: Long,
    enabled: Boolean,
    onSync: (String) -> Unit,
    onLogin: (String) -> Unit,
    onClear: (String) -> Unit,
) {
    ElevatedCard(modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(adapter.label.ifBlank { sourceLabel(adapter.platform) }, style = MaterialTheme.typography.titleMedium)
            Text(syncStatusText(adapter, now), style = MaterialTheme.typography.bodyMedium)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = { onLogin(adapter.platform) }, enabled = enabled) {
                    Text(if (adapter.loggedIn) "重新登录" else "登录")
                }
                OutlinedButton(
                    onClick = { onSync(adapter.platform) },
                    enabled = enabled && adapter.loggedIn,
                ) { Text(if (adapter.loggedIn) "同步" else "未登录") }
            }
            if (adapter.loggedIn || adapter.sync?.state == "needs_reauth") {
                OutlinedButton(onClick = { onClear(adapter.platform) }, enabled = enabled) { Text("清除登录") }
            }
            if (!adapter.loggedIn && adapter.sync?.state != "needs_reauth") {
                Text("在本机登录一次。不能使用官方 App 或电脑上的登录状态。", style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}
