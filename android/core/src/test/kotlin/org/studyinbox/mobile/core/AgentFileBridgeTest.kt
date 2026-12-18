package org.studyinbox.mobile.core

import kotlinx.serialization.json.*
import org.junit.Assert.*
import org.junit.Test
import org.studyinbox.mobile.core.local.*
import org.studyinbox.mobile.core.sync.AgentTaskSync
import org.studyinbox.mobile.core.sync.DeviceSyncClient

class AgentFileBridgeTest {
    private val now = "2026-12-17T16:00:00"
    private val book = LocalTaskBook(MemoryPersistence())
    private val bridge = AgentFileBridge(book)
    private val id = "manual:bridge:" + TaskIdentity.makeId("manual", null, "高数 📝", "微积分", "homework")
    private val add = """{"op":"task.add","entry":{"title":" 高数 📝 ","type":"homework","course":"微积分","due_at":"2026-12-20T15:59Z"}}"""

    @Test
    fun stateSerializesWhitelistedRowsWithNullsAndFlags() {
        assertTrue(run(add).ok)
        assertTrue(run(action("task.ignore", id)).ok)
        book.deleteTask("jw:deleted", now)
        book.putMeta("api.token", "never-export-this")
        val schedule = apiJson.parseToJsonElement("""{"id":2,"title":"示例","note":"备注","private":"omit"}""") as JsonObject
        val json = bridge.state(now, listOf(schedule))
        assertFalse(json.contains("never-export-this"))
        assertFalse(json.contains("private"))
        val state = apiJson.parseToJsonElement(json) as JsonObject
        assertEquals(JsonPrimitive(1), state["version"])
        assertEquals("study-inbox-android", state.text("app"))
        val task = state.rows("tasks").single()
        assertEquals(id, task.text("id"))
        assertEquals("manual", task.text("source"))
        assertEquals("manual", task.text("source_state"))
        assertEquals(JsonNull, task["native_id"])
        assertEquals("2026-12-20T23:59:00", task.text("due_at"))
        assertEquals("高数 📝", task.text("title"))
        assertEquals(17, task.size)
        assertEquals(id, state.rows("ignored").single().text("ref"))
        assertEquals("jw:deleted", state.rows("deleted").single().text("ref"))
        assertEquals("备注", state.rows("schedule").single().text("note"))
        assertEquals("3", state.text("revision"))
    }

    @Test
    fun dryRunSimulatesOrderedOperationsWithoutSavingAnything() {
        val result = run(add + "," + action("task.ignore", id), dryRun = true)
        assertTrue(result.ok)
        assertTrue(result.dryRun)
        assertEquals(0, result.applied)
        assertEquals(0L, result.revision)
        assertEquals(0, book.taskCount())
        assertEquals(0, book.pendingCount())
        assertTrue(book.ignoredEntries().isEmpty())
    }

    @Test
    fun appliesUpdateIgnoreUnignoreDeleteAndRetainsStableManualIdentity() {
        assertTrue(run(add).ok)
        val update = """{"op":"task.update","id":"$id","fields":{"title":"新标题","status":"done","due_date_hint":"2026-12-30","url":"https://example.invalid/a"}}"""
        assertTrue(run(update + "," + action("task.ignore", id)).ok)
        val task = checkNotNull(book.task(id))
        assertEquals("新标题", task.title)
        assertEquals("2026-12-30", task.dueDateHint)
        assertNull(task.dueAt)
        assertEquals(now, task.confirmedAt)
        assertTrue(book.visibleTasks().isEmpty())
        assertTrue(run(action("task.unignore", id)).ok)
        assertEquals(id, book.visibleTasks().single().id)
        assertTrue(run(action("task.delete", id)).ok)
        assertNull(book.task(id))
        assertTrue(book.ignoredEntries().isEmpty())
        assertFalse(run(add).ok)
        assertEquals(5, book.pendingCount())
    }

    @Test
    fun badBatchRollsBackTasksFlagsOpsAndRevision() {
        assertTrue(run(add).ok)
        val original = bridge.state(now, emptyList())
        val malformed = """{"op":"task.update","id":"$id","fields":{"source":"jw"}}"""
        val result = run(action("task.delete", id) + "," + malformed)
        assertFalse(result.ok)
        assertEquals(1, result.errors.single().index)
        assertEquals(0, result.applied)
        assertEquals(1L, result.revision)
        assertEquals(original, bridge.state(now, emptyList()))
        assertEquals(1, book.pendingCount())
    }

    @Test
    fun rejectsUnknownFieldsInvalidEnumsAndDangerousUrls() {
        val invalidEntries = listOf(
            """"title":" ","type":"exam"""",
            """"title":2,"type":"exam"""",
            """"title":"示例","type":"score"""",
            """"title":"示例","type":"exam","status":"maybe"""",
            """"title":"示例","type":"exam","url":"file:///etc/passwd"""",
            """"title":"示例","type":"exam","url":"javascript:alert(1)"""",
            """"title":"示例","type":"exam","url_kind":"extra"""",
            """"title":"示例","type":"exam","due_at":"2026-02-31T09:00"""",
            """"title":"示例","type":"exam","due_at":"2026-12-20T09:00","due_date_hint":"2026-12-20"""",
            """"title":"示例","type":"exam","native_id":"admin"""",
        )
        invalidEntries.forEach { assertFalse(it, run("""{"op":"task.add","entry":{$it}}""").ok) }
        assertFalse(bridge.execute("""{"version":1,"dry_run":"true","operations":[]}""", now).ok)
        assertFalse(bridge.execute("""{"version":2,"operations":[]}""", now).ok)
        assertFalse(bridge.execute("{", now).ok)
        assertEquals(0, book.taskCount())
    }

    @Test
    fun rejectsOversizedUtf8BeforeProcessingOperations() {
        val padding = "界".repeat(AgentFileBridge.MAX_BYTES / 3 + 1)
        val result = run(add + "," + action("task.ignore", padding))

        assertFalse(result.ok)
        assertEquals(BridgeError(-1, "操作文件超过 2 MiB"), result.errors.single())
        assertEquals(0, book.taskCount())
    }

    @Test
    fun missingTaskReceiptStaysSmallAndIdentifiesOperation() {
        val result = run(add + "," + action("task.ignore", "x".repeat(8192)))

        assertFalse(result.ok)
        assertEquals(1, result.errors.single().index)
        assertTrue(result.json().length < 512)
        assertEquals(0, book.taskCount())
    }

    @Test
    fun platformFlagsAndStatusUseDeviceV1AndAgentEditsStayQueuedSeparately() {
        val platformId = "jw:exam-1"
        book.upsertIncoming(listOf(StudyTask(platformId, "jw", "exam-1", "exam", "旧标题", status = "todo")), now)
        val update = """{"op":"task.update","id":"$platformId","fields":{"status":"done","title":"新标题"}}"""
        assertTrue(run(update + "," + action("task.ignore", platformId)).ok)
        val device = DeviceSyncClient(noNetwork, { "" }, { "" })
        val req = device.requestFor("android-test", "jw", book.platformTasks("jw"), book.pendingOps("jw"), 0)
        assertEquals(listOf("status", "ignore"), req.ops.map { it.op })
        assertEquals("新标题", req.items.single().title)
        book.clearOps("jw")
        assertEquals(AgentFileBridge.AGENT_QUEUE, book.pendingOps("jw").single().op)
        assertTrue(run(action("task.unignore", platformId) + "," + action("task.delete", platformId)).ok)
        val after = device.requestFor("android-test", "jw", book.platformTasks("jw"), book.pendingOps("jw"), 0)
        assertEquals(listOf("unignore", "delete"), after.ops.map { it.op })
        assertTrue(after.items.isEmpty())
    }

    @Test
    fun manualOpsUseIdempotentUpsertAndWaitForPcAcknowledgement() {
        assertTrue(run(add + "," + action("task.ignore", id) + "," + action("task.delete", id)).ok)
        val requests = mutableListOf<HttpRequest>()
        var fail = true
        val sync = AgentTaskSync(object : HttpTransport {
            override fun execute(request: HttpRequest): HttpResponse {
                requests += request
                if (fail) return HttpResponse(503, "{}")
                if (request.method == "DELETE") return HttpResponse(200, """{"deleted":true,"removed":0}""")
                return if (request.body!!.contains("task.delete")) {
                    HttpResponse(422, """{"detail":{"code":"not_found"}}""")
                } else HttpResponse(200, """{"ok":true,"results":[{}]}""")
            }
        }, book)
        assertThrows(ApiException::class.java) { sync.push(AgentFileBridge.AGENT_QUEUE, "http://localhost:9123", "test") }
        assertEquals(3, book.pendingCount())
        fail = false
        assertEquals(3, sync.push(AgentFileBridge.AGENT_QUEUE, "http://localhost:9123", "test"))
        assertEquals(0, book.pendingCount())
        assertTrue(requests[0].body!!.contains("task.upsert"))
        assertTrue(requests[0].body!!.contains(id))
        assertTrue(requests.dropLast(1).all { it.url.endsWith("/api/agent/v2/apply") })
        assertTrue(requests.last().url.endsWith("/api/tasks/" + java.net.URLEncoder.encode(id, "UTF-8").replace("+", "%20")))
        assertTrue(requests.all { it.headers == pcTokenHeaders("test") })
    }

    @Test
    fun storageFailureDoesNotLeaveHalfABatch() {
        val storage = object : TaskPersistence {
            override fun load() = TaskTables()
            override fun save(tables: TaskTables) { error("simulated disk failure") }
        }
        val failing = AgentFileBridge(LocalTaskBook(storage))
        val result = failing.execute("""{"version":1,"operations":[$add]}""", now)
        assertFalse(result.ok)
        assertEquals(0L, result.revision)
        assertEquals(-1, result.errors.single().index)
    }

    @Test
    fun taskAddUsesBridgeNamespaceDifferentFromPcManualHash() {
        val pcManualId = TaskIdentity.makeId("manual", null, "高数 📝", "微积分", "homework")
        assertTrue(run(add).ok)
        val state = apiJson.parseToJsonElement(bridge.state(now, emptyList())) as JsonObject
        val task = state.rows("tasks").single()
        assertEquals(id, task.text("id"))
        assertNotEquals(pcManualId, task.text("id"))
        assertTrue(task.text("id")?.startsWith("manual:bridge:") == true)
    }
    private fun run(operations: String, dryRun: Boolean = false) =
        bridge.execute("""{"version":1,"dry_run":$dryRun,"operations":[$operations]}""", now)

    private fun action(op: String, target: String) = """{"op":"$op","id":"$target"}"""

    private val noNetwork = object : HttpTransport {
        override fun execute(request: HttpRequest): HttpResponse = error("Unexpected network call")
    }
}
