package org.studyinbox.mobile.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ElevatedCard
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import org.studyinbox.mobile.core.AppState
import org.studyinbox.mobile.core.Connection

@Composable
fun SettingsScreen(
    state: AppState,
    onSave: (String, String) -> Unit,
    onRetest: () -> Unit,
    onBridge: () -> Unit,
) {
    var text by rememberSaveable { mutableStateOf("") }
    var token by rememberSaveable { mutableStateOf("") }
    var edited by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(state.baseUrl, state.agentToken) {
        if (!edited) {
            text = state.baseUrl
            token = state.agentToken
        }
    }
    Column(
        Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("电脑共享（可选）", style = MaterialTheme.typography.titleMedium)
        OutlinedTextField(
            value = text,
            onValueChange = {
                text = it
                edited = true
            },
            modifier = Modifier.fillMaxWidth(),
            singleLine = true,
            label = { Text("电脑地址，例如 http://192.168.1.8:8789") },
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Next),
        )
        OutlinedTextField(
            value = token,
            onValueChange = {
                token = it
                edited = true
            },
            modifier = Modifier.fillMaxWidth(),
            singleLine = true,
            label = { Text("Agent Token，可留空") },
            visualTransformation = PasswordVisualTransformation(),
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
            keyboardActions = KeyboardActions(onDone = { onSave(text, token) }),
        )
        Button(onClick = { onSave(text, token) }, enabled = !state.busy, modifier = Modifier.fillMaxWidth()) {
            Text(if (state.connection is Connection.Checking) "正在测试…" else "保存")
        }
        if (state.baseUrl.isNotBlank()) {
            TextButton(onClick = onRetest, enabled = !state.busy) { Text("再测一次电脑连接") }
        }
        StatusCard(state)
        LocalCard(state)
        TextButton(onClick = onBridge) { Text("外部 Agent（文件桥）") }
        state.addressWarning?.let { warning ->
            Text(warning, color = MaterialTheme.colorScheme.error)
        }
        Text(
            "手机自己保存任务。不填电脑地址也能登录平台、同步和查看。\n\n" +
                "要把任务给电脑或 iOS 网页看时：\n" +
                "1. 电脑上先 stop.cmd，再 start.cmd lan。窗口会打印局域网地址和 token。\n" +
                "2. 把地址和 STUDY_INBOX_AGENT_TOKEN 填到上面。末尾的 /web/ 可以不写。\n" +
                "3. 手机和电脑在同一个 Wi-Fi，或同一个 Tailscale 网络。不要把 8789 暴露到公网。\n\n" +
                "同步成功后，这台手机负责的平台会记在电脑上（owner=phone），电脑不再自己抓这些平台。冲突时以电脑返回的结果为准。「总览」从电脑读取日程表、成绩和网课数据，并在手机保留离线缓存。",
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@Composable
private fun LocalCard(state: AppState) {
    ElevatedCard(modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text("手机本地库", style = MaterialTheme.typography.titleMedium)
            Text("任务 ${state.localTaskCount} 条，还有 ${state.pendingOpCount} 条操作没推到电脑。")
            if (state.deviceId.isNotBlank()) Text("设备 ${state.deviceId}")
            Text(if (state.agentTokenSet) "已保存电脑 token。" else "还没有电脑 token。只在局域网回环或电脑不校验时能推送。")
        }
    }
}

@Composable
private fun StatusCard(state: AppState) {
    val (title, body) = when (val connection = state.connection) {
        Connection.NeedsSetup -> "尚未配置电脑" to "可以先用手机本地库。要共享给电脑时再填地址。"
        Connection.LocalOnly -> "只用手机本地库" to "没有填写电脑地址。平台登录和任务都在这台手机上。"
        Connection.Checking -> "正在测试连接" to "正在请求 ${state.baseUrl.ifBlank { "服务" }} 的健康检查。"
        is Connection.Online -> {
            val report = connection.report
            val headline = if (report.demo) "已连上演示服务" else "电脑可连接"
            val detail = buildString {
                append(if (report.demo) "演示数据不会访问真实学习平台。" else "健康检查已通过。任务仍以手机本地库为准，电脑只接收推送。")
                if (report.storeVersion != null) append(" 电脑数据版本 ${report.storeVersion}。")
                if (state.baseUrl.isNotBlank()) append("\n${state.baseUrl}")
            }
            headline to detail
        }
        is Connection.Offline -> "电脑暂时连不上" to connection.message
    }
    ElevatedCard(modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(title, style = MaterialTheme.typography.titleMedium)
            Text(body)
        }
    }
}
