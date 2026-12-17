package org.studyinbox.mobile.ui

import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.widget.Toast
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import org.studyinbox.mobile.core.AppState
import org.studyinbox.mobile.core.StudyTask
import org.studyinbox.mobile.core.clockText
import org.studyinbox.mobile.core.dueText
import org.studyinbox.mobile.core.openLinkLabel
import org.studyinbox.mobile.core.sourceLabel
import org.studyinbox.mobile.core.sourceStateLabel
import org.studyinbox.mobile.core.statusLabel
import org.studyinbox.mobile.core.typeLabel
import org.studyinbox.mobile.core.urlKindLabel

@Composable
fun DetailScreen(
    state: AppState,
    onStatus: (String, String, (Boolean) -> Unit) -> Unit,
    onIgnore: (String) -> Unit,
    onDelete: (String) -> Unit,
) {
    val task = state.selected
    if (task == null) {
        MessagePane(
            title = "这条事务不在当前列表里",
            body = "它可能刚被忽略、删除，或列表已经刷新。返回「学习」即可。",
        )
        return
    }
    var confirmIgnore by rememberSaveable { mutableStateOf(false) }
    var confirmDelete by rememberSaveable { mutableStateOf(false) }
    val now = System.currentTimeMillis()
    Column(
        Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(task.title, style = MaterialTheme.typography.headlineSmall)
        Text(
            listOf(typeLabel(task.type), sourceLabel(task.source), statusLabel(task.status)).joinToString(" · "),
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Fact("课程", task.course?.takeIf { it.isNotBlank() } ?: "未填写")
        Fact("时间", dueText(task, now))
        task.startAt?.takeIf { it.isNotBlank() }?.let { Fact("开始", clockText(it)) }
        task.dueDateHint?.takeIf { it.isNotBlank() }?.let { Fact("日期提示", it) }
        Fact("链接类型", urlKindLabel(task.urlKind))
        Fact("数据状态", sourceStateLabel(task.sourceState))
        Fact("最近同步", clockText(task.lastSyncedAt))
        task.confirmedAt?.takeIf { it.isNotBlank() }?.let { Fact("标记完成时间", clockText(it)) }
        if (task.sourceState == "needs_reauth") {
            Text("这个平台在手机上的登录已失效，旧记录还在。请到「设置 → 平台」重新登录后再同步。", color = MaterialTheme.colorScheme.error)
        }
        Text(
            "作业和通知只保存标题、课程、时间和链接，正文仍在原平台。用系统浏览器打开链接时，需要该浏览器自己的登录，应用里的 WebView 登录不会带过去。",
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        val url = task.url?.takeIf { it.startsWith("http://") || it.startsWith("https://") }
        if (url != null && task.urlKind != "none") {
            val context = LocalContext.current
            Button(onClick = { openLink(context, url) }, modifier = Modifier.fillMaxWidth(), enabled = !state.busy) {
                Text(openLinkLabel(task.urlKind))
            }
        }
        if (task.status == "done") {
            OutlinedButton(
                onClick = { onStatus(task.id, "todo") {} },
                enabled = !state.busy,
                modifier = Modifier.fillMaxWidth(),
            ) { Text("标为未完成") }
        } else {
            Button(
                onClick = { onStatus(task.id, "done") {} },
                enabled = !state.busy,
                modifier = Modifier.fillMaxWidth(),
            ) { Text("标记完成") }
        }
        OutlinedButton(
            onClick = { confirmIgnore = true },
            enabled = !state.busy,
            modifier = Modifier.fillMaxWidth(),
        ) { Text("忽略") }
        TextButton(
            onClick = { confirmDelete = true },
            enabled = !state.busy,
            modifier = Modifier.fillMaxWidth(),
        ) { Text("彻底删除", color = MaterialTheme.colorScheme.error) }
        Text("编号 ${task.id}", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
    if (confirmIgnore) {
        AlertDialog(
            onDismissRequest = { confirmIgnore = false },
            title = { Text("忽略这条事务？") },
            text = { Text("忽略后它会从「学习」移除，可以在「已忽略」里恢复。") },
            confirmButton = {
                TextButton(onClick = {
                    confirmIgnore = false
                    onIgnore(task.id)
                }) { Text("忽略") }
            },
            dismissButton = { TextButton(onClick = { confirmIgnore = false }) { Text("取消") } },
        )
    }
    if (confirmDelete) {
        AlertDialog(
            onDismissRequest = { confirmDelete = false },
            title = { Text("彻底删除？") },
            text = { Text("删除后这条记录不会再出现，之后同步也不会把它加回来。") },
            confirmButton = {
                TextButton(onClick = {
                    confirmDelete = false
                    onDelete(task.id)
                }) { Text("删除", color = MaterialTheme.colorScheme.error) }
            },
            dismissButton = { TextButton(onClick = { confirmDelete = false }) { Text("取消") } },
        )
    }
}

@Composable
private fun Fact(label: String, value: String) {
    Column {
        Text(label, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary)
        Text(value, style = MaterialTheme.typography.bodyLarge)
    }
}

internal fun openLink(context: android.content.Context, url: String) {
    val uri = try {
        Uri.parse(url)
    } catch (error: Exception) {
        null
    }
    if (uri == null || (uri.scheme != "http" && uri.scheme != "https")) {
        Toast.makeText(context, "这条链接无法在浏览器打开", Toast.LENGTH_SHORT).show()
        return
    }
    try {
        context.startActivity(Intent(Intent.ACTION_VIEW, uri))
    } catch (error: ActivityNotFoundException) {
        Toast.makeText(context, "没有找到可以打开链接的浏览器", Toast.LENGTH_SHORT).show()
    }
}
