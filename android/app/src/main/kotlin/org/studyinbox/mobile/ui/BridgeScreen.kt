package org.studyinbox.mobile.ui

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import org.studyinbox.mobile.BridgeUiState
import org.studyinbox.mobile.StudyInboxAndroidViewModel

@Composable
fun BridgeScreen(state: BridgeUiState, vm: StudyInboxAndroidViewModel) {
    val choose = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri ->
        if (uri != null) vm.selectBridgeFolder(uri)
    }
    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text("选择 DSH Go 等外部 Agent 能读取和写入的手机共享文件夹。导出状态后，由 Agent 写入 ops 文件，再在这里点执行。")
        Text(state.folder?.lastPathSegment ?: "尚未选择共享文件夹", style = MaterialTheme.typography.bodySmall)
        Button(onClick = { choose.launch(state.folder) }, enabled = !state.busy) { Text("选择文件夹") }
        val enabled = state.folder != null && !state.busy
        OutlinedButton(onClick = vm::exportBridge, enabled = enabled) { Text("导出状态") }
        OutlinedButton(onClick = vm::writeBridgeReadme, enabled = enabled) { Text("写 README.txt") }
        Button(onClick = vm::runBridgeOps, enabled = enabled) { Text("执行 ops") }
        if (state.busy) LinearProgressIndicator(Modifier.fillMaxWidth())
        state.message?.let { Text(it) }
        state.lastResult?.let {
            Text("最近结果", style = MaterialTheme.typography.titleMedium)
            Text(it, style = MaterialTheme.typography.bodySmall)
        }
    }
}
