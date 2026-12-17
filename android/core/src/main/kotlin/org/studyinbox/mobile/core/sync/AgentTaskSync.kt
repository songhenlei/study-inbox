package org.studyinbox.mobile.core.sync

import kotlinx.serialization.json.*
import org.studyinbox.mobile.core.*
import org.studyinbox.mobile.core.local.AgentFileBridge
import org.studyinbox.mobile.core.local.LocalTaskBook
import java.net.URLEncoder

/** Device v1 only carries platform snapshots and flags. Send file-bridge edits through Agent v2. */
internal class AgentTaskSync(private val transport: HttpTransport, private val book: LocalTaskBook) {
    fun push(platform: String, address: String, token: String): Int {
        val origin = (ServerAddress.normalize(address) as? AddressResult.Ok)?.origin ?: return 0
        val pending = book.pendingOps(platform).filter { it.op == AgentFileBridge.AGENT_QUEUE }
        for (op in pending) {
            val operation = apiJson.parseToJsonElement(checkNotNull(op.status)) as JsonObject
            val body = buildJsonObject {
                put("dry_run", false)
                put("operations", JsonArray(listOf(operation)))
            }
            val response = try {
                transport.execute(HttpRequest("POST", origin + "/api/agent/v2/apply", body.toString(),
                    headers = pcTokenHeaders(token)))
            } catch (error: TransportException) {
                throw ApiException(ApiErrorKind.NETWORK, "电脑暂时连不上，文件桥操作仍在队列中", cause = error)
            }
            val result = runCatching { apiJson.parseToJsonElement(response.body) as? JsonObject }.getOrNull()
            if (response.status !in 200..299) {
                if (response.status == 422 && result?.obj("detail")?.text("code") == "not_found") {
                    val name = operation.text("op")
                    if (name == "task.delete") deleteMissingTask(origin, token, op.taskId)
                    if (name == "task.delete" || name == "ignore.remove") {
                        book.acknowledgeAgent(op, null)
                        continue
                    }
                }
                throw ApiException(ApiErrorKind.HTTP, ApiParser.messageForStatus(response.status, response.body), response.status)
            }
            val row = result?.rows("results")?.singleOrNull()
            if (result?.flag("ok") != true || row == null) {
                throw ApiException(ApiErrorKind.PARSE, "电脑未确认文件桥操作，已保留队列")
            }
            val saved = row.obj("after")?.takeIf { operation.text("op") == "task.update" }?.let {
                ApiParser.parseTask(it.toString())
            }
            book.acknowledgeAgent(op, saved)
        }
        return pending.size
    }

    private fun deleteMissingTask(origin: String, token: String, id: String) {
        // The ordinary delete route writes the tombstone even when the row is already absent.
        val path = "/api/tasks/" + URLEncoder.encode(id, "UTF-8").replace("+", "%20")
        val response = try {
            transport.execute(HttpRequest("DELETE", origin + path, headers = pcTokenHeaders(token)))
        } catch (error: TransportException) {
            throw ApiException(ApiErrorKind.NETWORK, "电脑暂时连不上，文件桥操作仍在队列中", cause = error)
        }
        val confirmed = runCatching { apiJson.parseToJsonElement(response.body) as? JsonObject }.getOrNull()
        if (response.status !in 200..299 || confirmed?.flag("deleted") != true) {
            throw ApiException(ApiErrorKind.HTTP, "电脑未确认写入永久删除标记", response.status)
        }
    }
}
