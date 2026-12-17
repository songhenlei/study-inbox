package org.studyinbox.mobile.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ApiParserTest {
    @Test
    fun parsesTaskListAndIgnoresUnknownFields() {
        val tasks = ApiParser.parseTasks(
            """
            [{
              "id":"cx-1","source":"chaoxing","native_id":"hw-1","type":"homework",
              "title":"第一章练习","course":"高等数学A","start_at":null,
              "due_at":"2026-12-18T23:59:00","due_date_hint":null,"status":"todo",
              "url":"https://mooc1.chaoxing.com/work","url_kind":"detail","source_state":"ok",
              "last_synced_at":"2026-12-17T01:00:00Z","confirmed_at":null,
              "created_at":"2026-12-16T01:00:00Z","updated_at":"2026-12-17T01:00:00Z",
              "extra":"keep-going"
            }]
            """.trimIndent(),
        )
        assertEquals(1, tasks.size)
        assertEquals("第一章练习", tasks[0].title)
        assertEquals("高等数学A", tasks[0].course)
        assertEquals("todo", tasks[0].status)
        assertEquals("detail", tasks[0].urlKind)
        assertNull(tasks[0].confirmedAt)
    }

    @Test
    fun rejectsTaskPayloadThatIsNotAnArray() {
        val error = runCatching { ApiParser.parseTasks("""{"tasks":[]}""") }.exceptionOrNull() as ApiException
        assertEquals(ApiErrorKind.PARSE, error.kind)
        assertTrue(error.message!!.contains("事务列表"))
    }

    @Test
    fun rejectsRowMissingTitle() {
        val error = runCatching {
            ApiParser.parseTasks("""[{"id":"1","source":"jw","type":"exam","status":"todo"}]""")
        }.exceptionOrNull() as ApiException
        assertEquals(ApiErrorKind.PARSE, error.kind)
    }

    @Test
    fun parsesAdaptersIncludingIdleSync() {
        val adapters = ApiParser.parseAdapters(
            """
            [
              {"platform":"chaoxing","label":"学习通","logged_in":true,"sync":{"state":"ok","count":12,"last_success_at":"2026-12-17T01:00:00Z"}},
              {"platform":"yiban","label":"易班优课","logged_in":false,"sync":{"state":"idle"}}
            ]
            """.trimIndent(),
        )
        assertEquals("学习通", adapters[0].label)
        assertEquals(12, adapters[0].sync?.count)
        assertFalse(adapters[1].loggedIn)
        assertEquals("idle", adapters[1].sync?.state)
    }

    @Test
    fun emptyAdapterListIsValid() {
        assertTrue(ApiParser.parseAdapters("[]").isEmpty())
    }

    @Test
    fun parsesIgnoredItemsAndDropsBlankRefs() {
        val items = ApiParser.parseIgnored(
            """{"items":[
              {"kind":"task","ref":"cx-1","created_at":"2026-12-17T01:00:00Z","title":"练习","course":"高数"},
              {"kind":"course","ref":"jw|大学物理","created_at":"2026-12-17T02:00:00Z"},
              {"kind":"task","ref":""}
            ]}""",
        )
        assertEquals(2, items.size)
        assertEquals("练习", items[0].title)
        assertEquals("jw" to "大学物理", items[1].courseParts())
    }

    @Test
    fun healthRevisionAndSync() {
        assertTrue(ApiParser.parseHealth("""{"ok":true}"""))
        assertFalse(ApiParser.parseHealth("""{"ok":false}"""))
        val revision = ApiParser.parseRevision("""{"rev":4,"store_version":9}""")
        assertEquals(4, revision.rev)
        assertEquals(9, revision.storeVersion)
        val sync = ApiParser.parseSync("""{"synced":3,"platform":"chaoxing"}""")
        assertEquals(3, sync.synced)
        val error = runCatching { ApiParser.parseSync("""{"synced":-1,"platform":"jw"}""") }.exceptionOrNull()
        assertTrue(error is ApiException)
    }

    @Test
    fun countsGradesCoursesAndTimetable() {
        assertEquals(2, ApiParser.countArray("""[{"course":"高数"},{"course":"英语"}]"""))
        assertEquals(1, ApiParser.countCourses("""{"courses":[{"name":"网课"}],"generated_at":"2026-12-17T00:00:00Z"}"""))
        assertEquals(0, ApiParser.countCourses("""{"courses":[]}"""))
    }

    @Test
    fun readsNestedDetailMessage() {
        assertEquals(
            "v1 仅支持作业、考试、通知",
            ApiParser.messageForStatus(422, """{"detail":{"code":"validation_error","message":"v1 仅支持作业、考试、通知"}}"""),
        )
        assertEquals(
            "请求体必须是合法 JSON",
            ApiParser.messageForStatus(422, """{"detail":{"message":"请求体必须是合法 JSON"}}"""),
        )
        assertEquals(
            "服务返回 HTTP 422",
            ApiParser.messageForStatus(422, """{"detail":{"code":"validation_error"}}"""),
        )
        assertEquals(
            "服务返回 HTTP 422",
            ApiParser.messageForStatus(422, """{"detail":{"message":"  "}}"""),
        )
        assertEquals(
            "服务返回 HTTP 422",
            ApiParser.messageForStatus(422, """{"detail":{"message":{"nested":true}}}"""),
        )
        assertEquals(
            "服务返回 HTTP 422",
            ApiParser.messageForStatus(422, "{"),
        )
        val long = "测".repeat(200)
        assertEquals(180, ApiParser.messageForStatus(422, """{"detail":{"message":"$long"}}""").length)
    }

    @Test
    fun readsFastApiStringAndObjectDetails() {
        assertEquals(
            "学习通 登录已失效，请重新登录",
            ApiParser.messageForStatus(401, """{"detail":"学习通 登录已失效，请重新登录"}"""),
        )
        assertEquals(
            "这条记录已被彻底删除，无法恢复",
            ApiParser.messageForStatus(409, """{"detail":{"code":"permanently_deleted"}}"""),
        )
        assertEquals(
            "服务拒绝了这次操作。请用 start.cmd lan 启动，并在同一网络访问",
            ApiParser.messageForStatus(403, "not-json"),
        )
    }

    @Test
    fun encodesTaskIdBody() {
        assertEquals("""{"task_id":"cx/1"}""", ApiParser.taskIdJson("cx/1"))
    }
}

class ServerAddressTest {
    @Test
    fun normalizesLanWebPathAndEmulatorHost() {
        val lan = ServerAddress.normalize("  192.168.1.8:8789/web/ ") as AddressResult.Ok
        assertEquals("http://192.168.1.8:8789", lan.origin)
        assertTrue(lan.trustedNetwork)
        assertNull(lan.warning)
        val emulator = ServerAddress.normalize("http://10.0.2.2:8789/") as AddressResult.Ok
        assertEquals("http://10.0.2.2:8789", emulator.origin)
        assertTrue(emulator.trustedNetwork)
    }

    @Test
    fun acceptsTailscaleAndWarnsOnPublicDemoHost() {
        val tailscale = ServerAddress.normalize("https://pc.school.ts.net:8789") as AddressResult.Ok
        assertEquals("https://pc.school.ts.net:8789", tailscale.origin)
        assertTrue(tailscale.trustedNetwork)
        assertTrue((ServerAddress.normalize("http://100.64.0.1:8789") as AddressResult.Ok).trustedNetwork)
        assertTrue((ServerAddress.normalize("http://172.31.255.254:8789") as AddressResult.Ok).trustedNetwork)
        assertFalse((ServerAddress.normalize("http://100.128.0.1:8789") as AddressResult.Ok).trustedNetwork)
        assertFalse((ServerAddress.normalize("http://172.32.0.1:8789") as AddressResult.Ok).trustedNetwork)
        val demo = ServerAddress.normalize("https://demo.example.com") as AddressResult.Ok
        assertEquals("https://demo.example.com", demo.origin)
        assertFalse(demo.trustedNetwork)
        assertTrue(demo.warning!!.contains("演示服务"))
    }

    @Test
    fun rejectsUnsafeOrIncompleteAddresses() {
        listOf(
            "",
            "javascript:alert(1)",
            "file:///tmp",
            "http://user:pass@192.168.1.1:8789",
            "http://192.168.1.1:8789/api/tasks",
            "http://192.168.1.1:8789?token=1",
            "http://0172.16.0.1:8789",
            "http://10.1.1.257:8789",
            "http://8.8.8.8:8789/web/extra",
        ).forEach { raw ->
            assertTrue("$raw should be rejected", ServerAddress.normalize(raw) is AddressResult.Invalid)
        }
    }
}

class TaskQueryTest {
    private val now = java.time.Instant.parse("2026-12-17T04:00:00Z").toEpochMilli()

    @Test
    fun unfinishedHidesDoneAndExpiredHomeworkButKeepsPastExams() {
        val tasks = listOf(
            sample("todo", status = "todo", dueAt = "2026-12-18T23:59:00"),
            sample("done", status = "done", dueAt = "2026-12-18T23:59:00"),
            sample("old", status = "todo", dueAt = "2026-12-17T11:00:00"),
            sample("exam", type = "exam", status = "todo", dueAt = "2026-12-17T11:00:00"),
            sample("unknown", status = "unknown", dueAt = null),
        )
        val visible = TaskQuery().select(tasks, now).map { it.id }
        assertEquals(listOf("todo", "exam", "unknown"), visible)
        val expired = TaskQuery(showExpired = true, status = StatusFilter.ALL).select(tasks, now).map { it.id }
        assertTrue(expired.contains("old"))
    }

    @Test
    fun weekFilterUsesBeijingSevenDayBound() {
        val tasks = listOf(
            sample("inside", dueAt = "2026-12-24T23:00:00"),
            sample("edge", dueAt = "2026-12-25T00:00:00"),
            sample("done-soon", status = "done", dueAt = "2026-12-18T09:00:00"),
            sample("nodue", dueAt = null),
        )
        val ids = TaskQuery(status = StatusFilter.WITHIN_WEEK).select(tasks, now).map { it.id }
        assertEquals(listOf("inside"), ids)
    }

    @Test
    fun filtersBySourceAndType() {
        val tasks = listOf(
            sample("hw", source = "chaoxing", type = "homework"),
            sample("notice", source = "manual", type = "notice", dueAt = null),
            sample("exam", source = "jw", type = "exam"),
        )
        val notices = TaskQuery(status = StatusFilter.ALL, type = TypeFilter.NOTICE).select(tasks, now)
        assertEquals(listOf("notice"), notices.map { it.id })
        val jw = TaskQuery(status = StatusFilter.ALL, source = "jw").select(tasks, now)
        assertEquals(listOf("exam"), jw.map { it.id })
        assertEquals(listOf("chaoxing", "jw", "manual"), sourcesIn(tasks))
    }

    @Test
    fun plainDueIsBeijingTimeAndZuluIsAbsolute() {
        val plain = BeijingTime.parse("2026-12-18 23:59:00")
        val zoned = BeijingTime.parse("2026-12-18T15:59:00Z")
        assertEquals(plain, zoned)
        val text = dueText(sample("t", dueAt = "2026-12-18T23:59:00"), now)
        assertTrue(text.startsWith("12-18 23:59"))
        assertTrue(text.contains("还剩"))
    }

    private fun sample(
        id: String,
        source: String = "chaoxing",
        type: String = "homework",
        status: String = "todo",
        dueAt: String? = "2026-12-18T23:59:00",
    ) = StudyTask(
        id = id,
        source = source,
        type = type,
        title = "事项 $id",
        course = "课程",
        dueAt = dueAt,
        status = status,
        urlKind = "detail",
        sourceState = "ok",
    )
}
