package org.studyinbox.mobile.ui

import androidx.compose.foundation.layout.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import org.studyinbox.mobile.core.PlatformAdapter
import org.studyinbox.mobile.core.sourceLabel

@Composable
fun PlatformRow(
    adapter: PlatformAdapter,
    enabled: Boolean,
    onSync: (String) -> Unit,
    onLogin: (String) -> Unit,
    onClear: (String) -> Unit,
) {
    var more by remember { mutableStateOf(false) }
    val status = when (adapter.sync?.state) {
        "running" -> "正在同步"
        "needs_reauth" -> "登录已过期"
        "needs_vpn" -> "需连接校园网"
        "error" -> "同步失败"
        else -> if (adapter.loggedIn) "已登录" else "未登录"
    }
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(adapter.label.ifBlank { sourceLabel(adapter.platform) }, style = MaterialTheme.typography.titleSmall)
            Text(status, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        TextButton(onClick = { onLogin(adapter.platform) }, enabled = enabled) {
            Text(if (adapter.loggedIn || adapter.sync?.state == "needs_reauth") "重新登录" else "登录")
        }
        if (adapter.loggedIn || adapter.sync?.state == "needs_reauth") {
            Box {
                IconButton(onClick = { more = true }, enabled = enabled) {
                    Icon(Icons.Filled.MoreVert, contentDescription = adapter.label + "更多操作")
                }
                DropdownMenu(expanded = more, onDismissRequest = { more = false }) {
                    DropdownMenuItem(text = { Text("同步") }, enabled = adapter.loggedIn, onClick = {
                        more = false
                        onSync(adapter.platform)
                    })
                    DropdownMenuItem(text = { Text("清除登录") }, onClick = {
                        more = false
                        onClear(adapter.platform)
                    })
                }
            }
        }
    }
}
