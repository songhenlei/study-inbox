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
import androidx.compose.ui.unit.dp
import org.studyinbox.mobile.core.AppState
import org.studyinbox.mobile.core.Connection

@Composable
fun SettingsScreen(
    state: AppState,
    onSave: (String) -> Unit,
    onRetest: () -> Unit,
) {
    var text by rememberSaveable { mutableStateOf("") }
    var edited by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(state.baseUrl) {
        if (!edited) text = state.baseUrl
    }
    Column(
        Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("服务地址", style = MaterialTheme.typography.titleMedium)
        OutlinedTextField(
            value = text,
            onValueChange = {
                text = it
                edited = true
            },
            modifier = Modifier.fillMaxWidth(),
            singleLine = true,
            label = { Text("例如 http://192.168.1.8:8789") },
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Done),
            keyboardActions = KeyboardActions(onDone = { onSave(text) }),
        )
        Button(onClick = { onSave(text) }, enabled = !state.busy, modifier = Modifier.fillMaxWidth()) {
            Text(if (state.connection is Connection.Checking) "正在测试…" else "保存并测试连接")
        }
        if (state.baseUrl.isNotBlank()) {
            TextButton(onClick = onRetest, enabled = !state.busy) { Text("再测一次当前地址") }
        }
        StatusCard(state)
        state.addressWarning?.let { warning ->
            Text(warning, color = MaterialTheme.colorScheme.error)
        }
        Text(
            "手机和电脑要在同一个 Wi-Fi，或者都连在同一个 Tailscale 网络里。\n\n" +
                "1. 电脑上如果已经开过服务，先运行 stop.cmd，再运行 start.cmd lan。窗口会打印局域网地址。\n" +
                "2. 把地址填到上面，例如 http://192.168.1.8:8789。末尾的 /web/ 可以不写。\n" +
                "3. 模拟器访问电脑本机用 http://10.0.2.2:8789。\n" +
                "4. 点「保存并测试」。应用会请求 /api/health。\n\n" +
                "登录平台仍然在电脑上完成。手机只读写这台电脑上的收件箱，不会保存平台密码。HTTP 没有加密，只在可信网络使用，不要把服务暴露到公网。",
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@Composable
private fun StatusCard(state: AppState) {
    val (title, body) = when (val connection = state.connection) {
        Connection.NeedsSetup -> "尚未配置" to "填写地址后才能读取收件箱。"
        Connection.Checking -> "正在测试连接" to "正在请求 ${state.baseUrl.ifBlank { "服务" }} 的健康检查。"
        is Connection.Online -> {
            val report = connection.report
            val headline = if (report.demo) "已连接演示服务" else "已连接"
            val detail = buildString {
                append(if (report.demo) "演示数据不会访问真实学习平台。" else "健康检查已通过。")
                if (report.storeVersion != null) append(" 数据版本 ${report.storeVersion}。")
                if (state.baseUrl.isNotBlank()) append("\n${state.baseUrl}")
            }
            headline to detail
        }
        is Connection.Offline -> "连接失败" to connection.message
    }
    ElevatedCard(modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(title, style = MaterialTheme.typography.titleMedium)
            Text(body)
        }
    }
}
