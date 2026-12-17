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
import androidx.compose.material3.ElevatedCard
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import org.studyinbox.mobile.core.AppState
import org.studyinbox.mobile.core.IgnoredEntry
import org.studyinbox.mobile.core.LoadPhase
import org.studyinbox.mobile.core.clockText
import org.studyinbox.mobile.core.sourceLabel

@Composable
fun IgnoredScreen(
    state: AppState,
    onRestore: (IgnoredEntry) -> Unit,
    onRetry: () -> Unit,
) {
    when {
        state.baseUrl.isBlank() -> MessagePane(
            title = "还没有服务地址",
            body = "连上电脑后，才能查看和恢复已忽略的事务。",
        )
        state.ignoredPhase == LoadPhase.Loading && state.ignored.isEmpty() -> MessagePane(
            title = "正在读取已忽略",
            body = "稍等一下。",
        )
        state.ignoredPhase == LoadPhase.Failed && state.ignored.isEmpty() -> MessagePane(
            title = "没有读到已忽略列表",
            body = state.ignoredError ?: "请确认电脑上的服务已经启动。",
            action = "重试",
            onAction = onRetry,
        )
        state.ignored.isEmpty() -> MessagePane(
            title = "没有已忽略的事务",
            body = "在事务详情里点「忽略」后，会出现在这里，并且可以恢复。",
        )
        else -> LazyColumn(
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(16.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            items(state.ignored, key = { it.kind + ":" + it.ref }) { entry ->
                IgnoredCard(entry, !state.busy, onRestore)
            }
        }
    }
}

@Composable
private fun IgnoredCard(entry: IgnoredEntry, enabled: Boolean, onRestore: (IgnoredEntry) -> Unit) {
    val course = entry.courseParts()
    val title = when (entry.kind) {
        "task" -> entry.title?.takeIf { it.isNotBlank() } ?: "事务 ${entry.ref}"
        "course" -> course?.second ?: entry.ref
        else -> entry.ref
    }
    val subtitle = when (entry.kind) {
        "task" -> listOfNotNull(entry.course, "单条事务").joinToString(" · ")
        "course" -> "整门课程 · " + (course?.first?.let { sourceLabel(it) } ?: "")
        else -> "这类记录暂时不能在手机上恢复"
    }
    ElevatedCard(modifier = Modifier.fillMaxWidth()) {
        Row(
            Modifier.padding(16.dp).fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(title, style = MaterialTheme.typography.titleMedium)
                Text(subtitle, color = MaterialTheme.colorScheme.onSurfaceVariant)
                entry.createdAt?.let { Text("忽略于 ${clockText(it)}", style = MaterialTheme.typography.bodySmall) }
            }
            if (entry.kind == "task" || entry.kind == "course") {
                OutlinedButton(onClick = { onRestore(entry) }, enabled = enabled) { Text("恢复") }
            }
        }
    }
}
