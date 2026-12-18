package org.studyinbox.mobile.core

import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class InboxRepositoryTest {
    @Test
    fun usesRealPathsForReadAndWrite() {
        val transport = ScriptTransport { request ->
            when (request.url.substringAfter("http://10.0.2.2:8789").substringBefore('?')) {
                "/api/health" -> ok("""{"ok":true}""", mapOf("x-study-inbox-demo" to "1"))
                "/api/device/overview" -> ok("""{"ok":true,"revision":7}""")
                "/api/revision" -> fail(500, """{"detail":"no revision"}""")
                "/api/tasks" -> ok("""[{"id":"1","source":"manual","type":"notice","title":"提交材料","status":"unknown","url_kind":"none","source_state":"manual"}]""")
                "/api/tasks/a%2Fb" -> ok("""{"id":"a/b","source":"chaoxing","type":"homework","title":"练习","status":"done","url_kind":"detail","source_state":"ok"}""")
                "/api/ignore" -> ok("""{"ignored":1}""")
                "/api/delete" -> ok("""{"deleted":true,"removed":1}""")
                "/api/sync/chaoxing" -> ok("""{"synced":4,"platform":"chaoxing"}""")
                else -> fail(404, """{"detail":"missing ${request.method} ${request.url}"}""")
            }
        }
        val repository = InboxRepository(transport) { "http://10.0.2.2:8789/web/" }
        val report = repository.probe()
        assertTrue(report.demo)
        assertNull(report.rev)
        assertEquals(7L, report.storeVersion)
        assertEquals("提交材料", repository.tasks().single().title)
        val saved = repository.patchStatus("a/b", "done")
        assertEquals("done", saved.status)
        repository.ignoreTask("a/b")
        repository.deleteTask("a/b")
        repository.restore(IgnoredEntry(kind = "course", ref = "jw|大学物理"))
        assertEquals(4, repository.sync("chaoxing").synced)

        assertEquals("GET", transport.calls[0].method)
        assertTrue(transport.calls[0].url.endsWith("/api/health"))
        val patch = transport.calls.first { it.method == "PATCH" }
        assertEquals("http://10.0.2.2:8789/api/tasks/a%2Fb", patch.url)
        assertEquals("""{"status":"done"}""", patch.body)
        val ignore = transport.calls.first { it.method == "POST" && it.url.endsWith("/api/ignore") }
        assertEquals("""{"task_id":"a/b"}""", ignore.body)
        val restore = transport.calls.first { it.method == "DELETE" }
        assertEquals("http://10.0.2.2:8789/api/ignore?source=jw&course=%E5%A4%A7%E5%AD%A6%E7%89%A9%E7%90%86", restore.url)
        assertNull(restore.body)
        val sync = transport.calls.first { it.url.endsWith("/api/sync/chaoxing") }
        assertEquals("POST", sync.method)
        assertEquals(240_000, sync.timeoutMs)
        assertTrue(transport.calls.none { it.url.contains("Origin") })
    }

    @Test
    fun mapsRefusedAndHttpDetail() {
        val refused = InboxRepository(ScriptTransport { throw TransportException(TransportKind.REFUSED) }) { "http://127.0.0.1:8789" }
        val network = runCatching { refused.tasks() }.exceptionOrNull() as ApiException
        assertEquals(ApiErrorKind.NETWORK, network.kind)
        assertTrue(network.message!!.contains("start.cmd lan"))

        val http = InboxRepository(ScriptTransport {
            fail(409, """{"detail":"学习通 已在同步，请稍等"}""")
        }) { "http://127.0.0.1:8789" }
        val conflict = runCatching { http.sync("chaoxing") }.exceptionOrNull() as ApiException
        assertEquals(409, conflict.status)
        assertEquals("学习通 已在同步，请稍等", conflict.message)
    }

    @Test
    fun overviewTreatsFailedEndpointAsUnknown() {
        val repository = InboxRepository(ScriptTransport { request ->
            when {
                request.url.endsWith("/api/grades") -> ok("""[{"course":"高数"}]""")
                request.url.endsWith("/api/online-courses") -> fail(503, """{"detail":"暂不可用"}""")
                request.url.endsWith("/api/timetable") -> ok("[]")
                else -> fail(404, "{}")
            }
        }) { "http://127.0.0.1:8789" }
        val stats = repository.overview()
        assertEquals(1, stats.grades)
        assertNull(stats.onlineCourses)
        assertEquals(0, stats.timetableEntries)
    }

    @Test
    fun probeVerifiesProtectedOverviewWithBothTokenHeaders() {
        val secret = "lan-sync-token"
        val transport = ScriptTransport { request ->
            val path = request.url.substringAfter("http://192.168.1.8:8789")
            when (path) {
                "/api/health" -> ok("""{"ok":true}""")
                "/api/device/overview" -> {
                    val direct = request.headers["X-Study-Inbox-Agent-Token"]
                    val auth = request.headers["Authorization"]
                    when {
                        direct.isNullOrBlank() && auth.isNullOrBlank() ->
                            fail(401, """{"detail":{"code":"unauthorized","message":"missing"}}""")
                        direct == secret && auth == "Bearer $secret" ->
                            ok("""{"ok":true,"revision":11}""")
                        else ->
                            fail(403, """{"detail":{"code":"forbidden","message":"invalid"}}""")
                    }
                }
                "/api/revision" -> ok("""{"rev":3,"store_version":11}""")
                else -> fail(404, """{"detail":"missing"}""")
            }
        }
        val repo = InboxRepository(transport) { "http://192.168.1.8:8789" }

        val missing = runCatching { repo.probe("") }.exceptionOrNull() as ApiException
        assertEquals(401, missing.status)
        assertTrue(missing.message!!.contains("需要同步令牌"))

        val wrong = runCatching { repo.probe("wrong-token") }.exceptionOrNull() as ApiException
        assertEquals(403, wrong.status)
        assertTrue(wrong.message!!.contains("同步令牌无效"))

        val report = repo.probe(" $secret ")
        assertEquals(3L, report.rev)
        assertEquals(11L, report.storeVersion)
        val overviewCall = transport.calls.last { it.url.endsWith("/api/device/overview") }
        assertEquals(secret, overviewCall.headers["X-Study-Inbox-Agent-Token"])
        assertEquals("Bearer $secret", overviewCall.headers["Authorization"])
    }

    @Test
    fun blankAddressFailsBeforeNetwork() {
        val transport = ScriptTransport { error("should not send") }
        val repository = InboxRepository(transport) { "  " }
        val error = runCatching { repository.tasks() }.exceptionOrNull() as ApiException
        assertEquals(ApiErrorKind.CONFIG, error.kind)
        assertTrue(transport.calls.isEmpty())
    }
}

class StudyInboxModelTest {
    private val now = java.time.Instant.parse("2026-12-17T04:00:00Z").toEpochMilli()

    @Test
    fun bootstrapWithoutAddressDoesNotCallNetwork() = runBlocking {
        val transport = ScriptTransport { error("network") }
        val model = model(transport, "")
        model.bootstrap()
        assertTrue(model.state.value.connection is Connection.NeedsSetup)
        assertTrue(transport.calls.isEmpty())
    }

    @Test
    fun loadsTasksAndAppliesFilters() = runBlocking {
        val transport = script(
            tasks = """[
              {"id":"todo","source":"chaoxing","type":"homework","title":"练习","course":"高数","due_at":"2026-12-18T23:59:00","status":"todo","url_kind":"detail","source_state":"ok"},
              {"id":"done","source":"yiban","type":"homework","title":"已交","course":"英语","due_at":"2026-12-19T23:59:00","status":"done","url_kind":"detail","source_state":"ok"},
              {"id":"exam","source":"jw","type":"exam","title":"期末","course":"英语","due_at":"2026-12-20T09:00:00","status":"todo","url_kind":"notice","source_state":"ok"}
            ]""",
        )
        val model = model(transport, "http://192.168.1.8:8789/web")
        model.bootstrap()
        val state = model.state.value
        assertTrue(state.connection is Connection.Online)
        assertEquals("http://192.168.1.8:8789", state.baseUrl)
        assertEquals(listOf("todo", "exam"), state.visible.map { it.id })
        model.setQuery(TaskQuery(status = StatusFilter.ALL, source = "yiban"))
        assertEquals(listOf("done"), model.state.value.visible.map { it.id })
        assertEquals(1, transport.calls.count { it.url.endsWith("/api/adapters") })
    }

    @Test
    fun markDoneIgnoreAndSyncUpdateLocalState() = runBlocking {
        var tasks = """[{"id":"a/b","source":"chaoxing","type":"homework","title":"练习","course":"高数","due_at":"2026-12-18T23:59:00","status":"todo","url_kind":"detail","source_state":"ok"}]"""
        var ignored = """{"items":[]}"""
        val transport = ScriptTransport { request ->
            val path = request.url.substringAfter("http://127.0.0.1:8789").substringBefore('?')
            when {
                path == "/api/health" -> ok("""{"ok":true}""")
                path == "/api/device/overview" -> ok("""{"ok":true,"revision":2}""")
                path == "/api/revision" -> ok("""{"rev":1,"store_version":2}""")
                path == "/api/tasks" && request.method == "GET" -> ok(tasks)
                path == "/api/tasks/a%2Fb" && request.method == "PATCH" -> {
                    tasks = tasks.replace(""""status":"todo"""", """"status":"done"""")
                    ok(tasks.removePrefix("[").removeSuffix("]"))
                }
                path == "/api/ignore" && request.method == "POST" -> {
                    tasks = "[]"
                    ignored = """{"items":[{"kind":"task","ref":"a/b","title":"练习","course":"高数"}]}"""
                    ok("""{"ignored":1}""")
                }
                path == "/api/ignore" && request.method == "GET" -> ok(ignored)
                path == "/api/ignore" && request.method == "DELETE" -> {
                    tasks = """[{"id":"a/b","source":"chaoxing","type":"homework","title":"练习","course":"高数","due_at":"2026-12-18T23:59:00","status":"done","url_kind":"detail","source_state":"ok"}]"""
                    ignored = """{"items":[]}"""
                    ok("""{"removed":1}""")
                }
                path == "/api/adapters" -> ok("""[{"platform":"chaoxing","label":"学习通","logged_in":true,"sync":{"state":"idle"}},{"platform":"yiban","label":"易班优课","logged_in":false,"sync":{"state":"idle"}}]""")
                path == "/api/sync/chaoxing" -> ok("""{"synced":6,"platform":"chaoxing"}""")
                path == "/api/grades" -> ok("[]")
                path == "/api/online-courses" -> ok("""{"courses":[{"name":"线性代数"}]}""")
                path == "/api/timetable" -> ok("""[{},{}]""")
                else -> fail(500, """{"detail":"unexpected ${request.method} $path"}""")
            }
        }
        val model = model(transport, "http://127.0.0.1:8789")
        model.bootstrap()
        assertTrue(model.setStatus("a/b", "done"))
        assertEquals("done", model.state.value.tasks.single().status)
        assertEquals("已标记完成", model.state.value.notice)
        assertTrue(model.ignoreTask("a/b"))
        assertTrue(model.state.value.tasks.isEmpty())
        model.refreshIgnored()
        assertEquals("a/b", model.state.value.ignored.single().ref)
        assertTrue(model.restore(model.state.value.ignored.single()))
        assertEquals("a/b", model.state.value.tasks.single().id)
        model.syncAll()
        val sync = model.state.value.sync!!
        assertFalse(sync.running)
        assertEquals(listOf("学习通：本次读到 6 条"), sync.lines)
        assertEquals(1, model.state.value.overview?.onlineCourses)
        assertEquals(2, model.state.value.overview?.timetableEntries)
        assertTrue(transport.calls.none { it.method == "POST" && it.url.contains("/api/sync/yiban") })
    }

    @Test
    fun networkFailureKeepsSetupMessage() = runBlocking {
        val model = model(ScriptTransport { throw TransportException(TransportKind.TIMEOUT) }, "http://192.168.0.8:8789")
        model.bootstrap()
        val connection = model.state.value.connection
        assertTrue(connection is Connection.Offline)
        assertTrue((connection as Connection.Offline).message.contains("超时"))
        assertEquals(LoadPhase.Failed, model.state.value.tasksPhase)
    }

    @Test
    fun malformedTaskListSurfacesParseError() = runBlocking {
        val model = model(
            script(tasks = """{"unexpected":true}"""),
            "http://127.0.0.1:8789",
        )
        model.bootstrap()
        assertTrue(model.state.value.connection is Connection.Online)
        assertEquals(LoadPhase.Failed, model.state.value.tasksPhase)
        assertTrue(model.state.value.listError!!.contains("事务列表"))
    }

    @Test
    fun syncWithoutLoginDoesNotPost() = runBlocking {
        val transport = script(adapters = "[]")
        val model = model(transport, "http://127.0.0.1:8789")
        model.bootstrap()
        model.syncAll()
        assertEquals("没有已登录的平台", model.state.value.sync?.headline)
        assertTrue(transport.calls.none { it.url.contains("/api/sync/") })
    }

    private fun model(transport: HttpTransport, url: String): StudyInboxModel {
        val holder = arrayOf(url)
        return StudyInboxModel(InboxRepository(transport) { holder[0] }, clock = { now })
    }

    private fun script(
        tasks: String = "[]",
        adapters: String = """[{"platform":"chaoxing","label":"学习通","logged_in":false,"sync":{"state":"idle"}}]""",
    ) = ScriptTransport { request ->
        when (request.url.substringAfterLast("/api/")) {
            "health" -> ok("""{"ok":true}""")
            "device/overview" -> ok("""{"ok":true,"revision":1}""")
            "revision" -> ok("""{"rev":1,"store_version":1}""")
            "tasks" -> ok(tasks)
            "adapters" -> ok(adapters)
            "grades" -> ok("[]")
            "online-courses" -> ok("""{"courses":[]}""")
            "timetable" -> ok("[]")
            else -> fail(404, """{"detail":"missing"}""")
        }
    }
}

private class ScriptTransport(
    private val handler: (HttpRequest) -> HttpResponse,
) : HttpTransport {
    val calls = mutableListOf<HttpRequest>()
    override fun execute(request: HttpRequest): HttpResponse {
        calls += request
        return handler(request)
    }
}

private fun ok(body: String, headers: Map<String, String> = emptyMap()) = HttpResponse(200, body, headers)

private fun fail(status: Int, body: String) = HttpResponse(status, body)
