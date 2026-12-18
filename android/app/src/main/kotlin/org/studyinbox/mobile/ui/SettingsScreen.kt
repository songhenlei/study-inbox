package org.studyinbox.mobile.ui

import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import org.studyinbox.mobile.PcOverviewState
import org.studyinbox.mobile.R
import org.studyinbox.mobile.core.AppState
import org.studyinbox.mobile.core.Connection
import org.studyinbox.mobile.core.text

@Composable
fun SettingsScreen(
    state: AppState,
    data: PcOverviewState,
    onSave: (String, String) -> Unit,
    onRefresh: () -> Unit,
    onSyncAll: () -> Unit,
    onSync: (String) -> Unit,
    onLogin: (String) -> Unit,
    onClear: (String) -> Unit,
    onIgnored: () -> Unit,
    onWeb: () -> Unit,
    onBridge: () -> Unit,
) {
    var address by rememberSaveable(state.baseUrl) { mutableStateOf(state.baseUrl) }
    var token by remember(state.agentToken) { mutableStateOf(state.agentToken) }
    var advanced by rememberSaveable { mutableStateOf(false) }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp)) {
        SettingsSection("平台") {
            Button(onClick = onSyncAll, enabled = !state.busy, shape = MaterialTheme.shapes.small) {
                Text(if (state.sync?.running == true) "正在同步" else "全部同步")
            }
            Text("登录后会自动同步学习任务", style = MaterialTheme.typography.bodySmall)
            state.adapters.forEach { platform ->
                HorizontalDivider()
                PlatformRow(platform, !state.busy, onSync, onLogin, onClear)
            }
        }
        SettingsSection("管理") {
            TextButton(onClick = onIgnored) { Text("已忽略 (" + state.ignored.size + ")") }
        }
        SettingsSection("连接电脑（可选）") {
            OutlinedTextField(address, { address = it }, Modifier.fillMaxWidth(), singleLine = true,
                label = { Text("电脑地址") }, placeholder = { Text("http://192.168.1.8:8789") })
            OutlinedTextField(token, { token = it }, Modifier.fillMaxWidth(), singleLine = true,
                label = { Text("同步令牌") }, visualTransformation = PasswordVisualTransformation())
            when (val connection = state.connection) {
                Connection.Checking -> Text("正在测试连接…")
                is Connection.Online -> Text("已连接电脑")
                is Connection.Offline -> Text(connection.message, color = MaterialTheme.colorScheme.error)
                else -> Unit
            }
            if (state.baseUrl.isNotBlank() && !state.agentTokenSet) {
                Text("通过局域网连接时，读取和同步电脑数据都需要同步令牌（可在电脑端设置或启动窗口复制）。", style = MaterialTheme.typography.bodySmall)
            }
            state.addressWarning?.let { Text(it, color = MaterialTheme.colorScheme.error) }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = { onSave(address, token) }, enabled = !state.busy, shape = MaterialTheme.shapes.small) { Text("保存并测试") }
                TextButton(onClick = onRefresh, enabled = state.baseUrl.isNotBlank() && !data.loading) {
                    Text(if (data.loading) "正在刷新…" else "刷新数据")
                }
            }
            if (data.online && !data.loading && data.error == null) Text("日程、成绩和网课已刷新", style = MaterialTheme.typography.bodySmall)
            data.error?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
            TextButton(onClick = onWeb) { Text("电脑版（备用）") }
        }
        SettingsSection("Agent") {
            Text("通过共享文件夹，让外部工具整理学习任务。", style = MaterialTheme.typography.bodySmall)
            TextButton(onClick = onBridge) { Text("外部 Agent（文件桥）") }
        }
        SettingsSection("高级信息") {
            TextButton(onClick = { advanced = !advanced }) { Text(if (advanced) "收起" else "展开") }
            if (advanced) {
                Text("本地数据 " + state.localTaskCount + " 条")
                Text("数据版本 " + (data.snapshot?.payload?.text("revision")
                    ?: (state.connection as? Connection.Online)?.report?.storeVersion ?: state.localRevision))
                Text("待同步操作 " + state.pendingOpCount + " 条")
                Text("设备 ID " + state.deviceId.ifBlank { "—" })
                state.sync?.lines?.forEach { Text(it, style = MaterialTheme.typography.bodySmall) }
            }
        }
        Row(Modifier.align(Alignment.CenterHorizontally), verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Image(painterResource(R.drawable.coursesail), contentDescription = null, modifier = Modifier.size(24.dp))
            Text(stringResource(R.string.app_name) + " CourseSail", style = MaterialTheme.typography.labelLarge,
                color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@Composable
private fun SettingsSection(title: String, content: @Composable ColumnScope.() -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(title, Modifier.padding(start = 12.dp), style = MaterialTheme.typography.labelLarge,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
        Card(modifier = Modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)) {
            Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp), content = content)
        }
    }
}
