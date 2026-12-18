package org.studyinbox.mobile.data

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.DocumentsContract
import android.provider.DocumentsContract.Document
import java.nio.charset.CharacterCodingException
import org.studyinbox.mobile.core.local.AgentFileBridge

class BridgeFolder(context: Context) {
    private val resolver = context.contentResolver
    private val prefs = context.getSharedPreferences("agent_file_bridge", Context.MODE_PRIVATE)
    val folder: Uri? get() = prefs.getString("tree", null)?.let(Uri::parse)
    val lastResult: String? get() = prefs.getString("result", null)

    fun select(uri: Uri) {
        val flags = Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION
        resolver.takePersistableUriPermission(uri, flags)
        val previous = folder
        prefs.edit().putString("tree", uri.toString()).apply()
        if (previous != null && previous != uri) runCatching {
            resolver.releasePersistableUriPermission(previous, flags)
        }
    }

    fun recordResult(body: String) {
        prefs.edit().putString("result", body).apply()
    }

    fun readOps(): String {
        val tree = checkNotNull(folder) { "请先选择共享文件夹" }
        val uri = find(tree, "study-inbox-ops.json") ?: error("文件夹里没有 study-inbox-ops.json")
        return checkNotNull(resolver.openInputStream(uri)) { "无法读取操作文件" }.use { input ->
            val bytes = java.io.ByteArrayOutputStream()
            val buffer = ByteArray(8192)
            while (true) {
                val count = input.read(buffer)
                if (count < 0) break
                require(bytes.size() + count <= AgentFileBridge.MAX_BYTES) { "操作文件超过 2 MiB" }
                bytes.write(buffer, 0, count)
            }
            try {
                Charsets.UTF_8.newDecoder().decode(java.nio.ByteBuffer.wrap(bytes.toByteArray())).toString()
            } catch (error: CharacterCodingException) {
                throw IllegalArgumentException("操作文件必须使用 UTF-8 编码", error)
            }
        }
    }

    fun write(name: String, body: String) {
        val tree = checkNotNull(folder) { "请先选择共享文件夹" }
        val root = DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree))
        val existing = find(tree, name)
        val uri = existing ?: DocumentsContract.createDocument(
            resolver, root, if (name.endsWith(".json")) "application/json" else "text/plain", name,
        ) ?: error("文件夹无法创建 $name")
        try {
            // Providers may suffix the name on a collision. The other app reads a fixed name.
            if (existing == null) {
                check(find(tree, name) == uri) { "共享文件夹无法按约定文件名创建 $name" }
            }
            checkNotNull(resolver.openOutputStream(uri, "wt")) { "无法写入 $name" }.use {
                it.write(body.toByteArray(Charsets.UTF_8))
            }
        } catch (error: Exception) {
            if (existing == null) runCatching { DocumentsContract.deleteDocument(resolver, uri) }
            throw error
        }
    }

    private fun find(tree: Uri, name: String): Uri? {
        val children = DocumentsContract.buildChildDocumentsUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree))
        val columns = arrayOf(Document.COLUMN_DOCUMENT_ID, Document.COLUMN_DISPLAY_NAME, Document.COLUMN_MIME_TYPE)
        return checkNotNull(resolver.query(children, columns, null, null, null)) { "无法读取共享文件夹" }.use { cursor ->
            var match: Uri? = null
            while (cursor.moveToNext()) {
                if (cursor.getString(1) != name) continue
                check(match == null) { "共享文件夹中有多个名为 $name 的文件" }
                check(cursor.getString(2) != Document.MIME_TYPE_DIR) { "$name 是文件夹，请移走后重试" }
                match = DocumentsContract.buildDocumentUriUsingTree(tree, cursor.getString(0))
            }
            match
        }
    }

    companion object {
        val README = """
            课帆 CourseSail Android · 外部 Agent 文件桥 v1

            1. 在 App 选择本目录并点「导出状态」。Agent 读 study-inbox-state.json。
            2. Agent 写 UTF-8 文件 study-inbox-ops.json。写完后，用户在 App 点「执行 ops」。
            3. 查看 study-inbox-result.json。变更后重新导出状态。App 不轮询文件夹。

            state 包含本地 tasks、ignored、deleted 和最近从电脑获取的 schedule。
            revision 是手机本地任务版本，schedule 以总览获取时间为准。state 不包含登录凭据。
            ops 示例（预览无写入，确认后把 true 改成 false）：
            {"version":1,"dry_run":true,"operations":[{"op":"task.add","entry":{"title":"示例作业","type":"homework","due_at":"2026-12-20T23:59:00"}}]}

            支持 task.add（entry）、task.update（id 和 fields）、task.ignore、task.unignore、
            task.delete（后三种只带 id）。新增必须给 title、type。可写 course、start_at、due_at、
            due_date_hint、status、url、url_kind。类型 homework/exam/notice/course，状态 todo/done/unknown。
            状态字段为 done 时 App 记录确认时间。日期格式 YYYY-MM-DD，时间为 ISO 8601，
            无时区按北京时间。due_at 和 due_date_hint 互斥。URL 只接受 http/https。
            删除是永久的。手动任务 ID 与电脑的 TaskIdentity 规则一致，更新时 ID 保持不变。

            每批 1–100 条，最多 2 MiB。dry_run 可省略，默认执行。校验或保存失败时整个本地批次回滚。
            result.applied 是已提交条数，errors.index 从 0 开始，-1 表示文件或保存错误。
            结果写入共享目录依赖文件提供方，若写结果失败，请先看 App 的最近结果，再决定是否重试。
            同步时才推送到电脑。平台字段可能被后续平台抓取覆盖，未同步的操作会保留在本机队列。
            请只给信任的 Agent 访问此目录。不同文件提供方和工具对目录的访问能力可能不同。
        """.trimIndent() + "\n"
    }
}
