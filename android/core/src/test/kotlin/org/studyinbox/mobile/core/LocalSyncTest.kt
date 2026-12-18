package org.studyinbox.mobile.core

import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.studyinbox.mobile.core.adapters.ChaoxingCourse
import org.studyinbox.mobile.core.adapters.ChaoxingParser
import org.studyinbox.mobile.core.adapters.JwParser
import org.studyinbox.mobile.core.adapters.MoocParser
import org.studyinbox.mobile.core.adapters.YibanParser
import org.studyinbox.mobile.core.adapters.YuketangParser
import org.studyinbox.mobile.core.local.AgentFileBridge
import org.studyinbox.mobile.core.local.LocalTaskBook
import org.studyinbox.mobile.core.local.MemoryPersistence
import org.studyinbox.mobile.core.local.PendingOp
import org.studyinbox.mobile.core.local.PlatformCatalog
import org.studyinbox.mobile.core.local.TaskIdentity
import org.studyinbox.mobile.core.local.TaskRules
import org.studyinbox.mobile.core.sync.DeviceSyncClient
import org.studyinbox.mobile.core.sync.FetchResult
import org.studyinbox.mobile.core.sync.PcSettings
import org.studyinbox.mobile.core.sync.PhoneInboxModel
import org.studyinbox.mobile.core.sync.PlatformFetcher
import org.studyinbox.mobile.core.sync.PlatformSessions

class LocalSyncTest {
    private val now = "2026-12-17T09:00:00"
    private val millis = java.time.LocalDateTime.parse(now).toInstant(java.time.ZoneOffset.ofHours(8)).toEpochMilli()

    @Test
    fun latePcProbeCannotRestoreAnOldAddressOrAttachTheNewToken() = runBlocking {
        val oldAddress = "http://192.0.2.1:9000"
        val oldStarted = CompletableDeferred<Unit>()
        val releaseOld = CountDownLatch(1)
        var settings = PcSettings(oldAddress, "old-test")
        val transport = object : HttpTransport {
            override fun execute(request: HttpRequest): HttpResponse {
                if (request.url == "$oldAddress/api/health") {
                    assertEquals("Bearer old-test", request.headers["Authorization"])
                    oldStarted.complete(Unit)
                    check(releaseOld.await(10, TimeUnit.SECONDS))
                }
                return HttpResponse(200, """{"ok":true}""")
            }
        }
        val model = PhoneInboxModel(
            LocalTaskBook(MemoryPersistence()), FakeSessions(), FakeFetcher(FetchResult.Tasks(emptyList())),
            transport, { settings }, "android-test",
        )
        val oldProbe = launch { model.onPcChanged() }
        try {
            withTimeout(5_000) { oldStarted.await() }
            settings = PcSettings("", "new-test")
            model.onPcChanged()
        } finally {
            releaseOld.countDown()
        }
        oldProbe.join()
        assertEquals("", model.state.value.baseUrl)
        assertEquals("new-test", model.state.value.agentToken)
        assertEquals(Connection.LocalOnly, model.state.value.connection)
    }

    @Test
    fun jwExpiresPathScopedSessionWithoutChangingLoginDetection() {
        val target = "https://jwglxt.zstu.edu.cn/jwglxt/"
        val lines = PlatformCatalog.cookieExpirations("jw")
        assertTrue((target to "JSESSIONID=; Max-Age=0; Path=/jwglxt") in lines)
        assertTrue(("https://sso.zstu.edu.cn/" to "SOURCEID_TGC=; Max-Age=0; Path=/") in lines)
        assertTrue(lines.none { (_, header) -> header.endsWith("Domain=.zstu.edu.cn") })
        assertFalse(PlatformCatalog.sessionReady("jw", "https://sso.zstu.edu.cn/login",
            "JSESSIONID=value; SOURCEID_TGC=value; SESSION=value"))
    }

    @Test
    fun makeIdMatchesPython() {
        assertEquals("yiban:hw:1", TaskIdentity.makeId("yiban", "hw:1", "t", "c", "homework"))
        assertEquals("jw:exam:abc", TaskIdentity.makeId("jw", "exam:abc", "期末", "英语", "exam"))
        val payload = TaskIdentity.pythonJsonArray(listOf("yiban", "作业", "高数", "homework"))
        assertEquals("[\"yiban\", \"\\u4f5c\\u4e1a\", \"\\u9ad8\\u6570\", \"homework\"]", payload)
        assertEquals("01885a139c4f", TaskIdentity.sha1Hex(payload).take(12))
        assertEquals("01885a139c4f", TaskIdentity.makeId("yiban", null, "作业", "高数", "homework"))
        assertEquals("e62c99a6d2f7", TaskIdentity.makeId("chaoxing", "", "练习", null, "homework"))
        assertEquals("a9993e364706", TaskIdentity.sha1Hex("abc").take(12))
    }

    @Test
    fun mergeKeepsConfirmedDoneAndSkipsDeleted() {
        val book = LocalTaskBook(MemoryPersistence())
        book.upsertIncoming(listOf(sample(nativeId = "hw:1", title = "作业一", status = "todo")), now)
        val id = book.visibleTasks().single().id
        assertEquals("yiban:hw:1", id)
        val saved = book.setStatus(id, "done", now)
        assertEquals(now, saved?.confirmedAt)
        book.upsertIncoming(listOf(sample(nativeId = "hw:1", title = "作业一改", status = "todo")), "2026-12-17T10:00:00")
        val merged = book.visibleTasks().single()
        assertEquals("done", merged.status)
        assertEquals(now, merged.confirmedAt)
        assertEquals("作业一改", merged.title)

        book.deleteTask(id, now)
        book.upsertIncoming(listOf(sample(nativeId = "hw:1", title = "作业一", status = "todo")), now)
        assertTrue(book.visibleTasks().isEmpty())
        assertTrue(book.platformTasks("yiban").isEmpty())
    }

    @Test
    fun pruneMatchesPcRules() {
        val book = LocalTaskBook(MemoryPersistence())
        book.upsertIncoming(
            listOf(
                sample(nativeId = "past", title = "已交", status = "done", dueAt = "2026-12-01T00:00:00"),
                sample(nativeId = "future", title = "提前交", status = "done", dueAt = "2026-12-20T00:00:00"),
                sample(nativeId = "kept", title = "未交", status = "todo", dueAt = "2026-12-01T00:00:00"),
                sample(nativeId = "exam", title = "旧考试", status = "done", type = "exam", startAt = "2026-12-01T08:00:00", dueAt = "2026-12-01T10:00:00"),
                sample(source = "chaoxing", nativeId = "q", title = "章节测验", status = "todo"),
                sample(source = "chaoxing", nativeId = "ok", title = "第二章作业", status = "todo"),
            ),
            now,
        )
        val titles = book.visibleTasks().map { it.title }.toSet()
        assertFalse("已交" in titles)
        assertTrue("提前交" in titles)
        assertTrue("未交" in titles)
        assertFalse("旧考试" in titles)
        assertFalse("章节测验" in titles)
        assertTrue("第二章作业" in titles)

        book.upsertIncoming(listOf(sample(nativeId = "ignored", title = "忽略的已交", status = "todo", dueAt = "2026-12-01T00:00:00")), now)
        val ignoredId = book.visibleTasks().first { it.title == "忽略的已交" }.id
        book.ignore("task", ignoredId, now)
        book.upsertIncoming(listOf(sample(nativeId = "ignored", title = "忽略的已交", status = "done", dueAt = "2026-12-01T00:00:00")), now)
        book.prune(now)
        assertTrue(book.platformTasks("yiban").any { it.id == ignoredId })
        assertTrue(book.visibleTasks().none { it.id == ignoredId })
    }

    @Test
    fun quizWordsMatchPc() {
        assertFalse(TaskRules.isChapterQuizOrExercise("第二章作业"))
        assertTrue(TaskRules.isChapterQuizOrExercise("章节测验"))
        assertTrue(TaskRules.isChapterQuizOrExercise("函数练习"))
        assertFalse(TaskRules.isChapterQuizOrExercise("社会实践作业"))
    }

    @Test
    fun parsersProduceStableTasks() {
        val groups = YibanParser.groups("""{"items":[{"url":"/group/9","title":"课程 高数"}]}""")
        assertEquals("9" to "高数", groups.single())
        val homework = """<li><p class="hw-title">实践作业</p><p class="flow">截止时间：2026.12.20 23:59</p><a href="/group/9/homework/42/detail">打开</a></li>"""
        val detail = """<input class="submit-hw" value="重新提交">"""
        val exam = """<li data-exam-id="7"><p title="习题测试"></p><span class="status">【进行中】</span><p class="bgc">2026.12.20 08:00 - 2026.12.20 10:00</p></li>"""
        val tasks = YibanParser.tasks("9", "高数", homework, exam, mapOf("https://www.yooc.me/group/9/homework/42/detail" to detail), now)
        assertEquals("hw:9:42", tasks[0].nativeId)
        assertEquals("done", tasks[0].status)
        assertEquals("2026-12-20T23:59:00", tasks[0].dueAt)
        assertEquals("exam:9:7", tasks[1].nativeId)
        assertEquals("todo", tasks[1].status)
        assertEquals("https://exam.yooc.me/group/9/exam/7", tasks[1].url)

        val rooms = YuketangParser.classrooms("""{"data":{"list":[{"classroom_id":"12","course":{"name":"英语"}}]}}""")
        assertEquals("英语", rooms?.get("12"))
        val todo = YuketangParser.activities(
            "12",
            "英语",
            """{"data":{"result":[{"name":"第二章作业","type":6,"leaf_id":"88","score_deadline":"2026-12-20 23:59:00"}]}}""",
            """{"data":{"activities":[{"title":"函数练习","type":6,"id":"9","is_finished":false}]}}""",
            now,
        )
        assertEquals(1, todo.size)
        assertEquals("todo:12:88", todo[0].nativeId)
        assertEquals("homework", todo[0].type)

        val jw = JwParser.exams(
            """{"items":[{"kcmc":"大学物理","ksmc":"期末","kssj":"2027-01-12(08:30-10:30)","sjbh":"abc","kch":"P1"}]}""",
            """{"items":[]}""",
            emptyMap(),
            now,
        )
        assertEquals("jw", jw.single().source)
        assertEquals("exam:a9993e364706", jw.single().nativeId)
        assertEquals("todo", jw.single().status)
        assertEquals("2027-01-12T08:30:00", jw.single().startAt)
        assertEquals("2027-01-12T08:30:00", jw.single().dueAt)
        assertEquals("2025", JwParser.guessTerm(2026, 3).first)
        assertEquals("12", JwParser.guessTerm(2026, 3).second)

        val graded = JwParser.exams(
            """{"items":[{"kcmc":"大学物理","ksmc":"期末","kssj":"2027-01-12(08:30-10:30)","kch":"P1","xnm":"2026","xqm":"3"}]}""",
            """{"items":[{"kcmc":"大学物理","cj":"90","xnm":"2026","xqm":"3","cjsfzf":"否"}]}""",
            emptyMap(),
            now,
        )
        assertEquals("done", graded.single().status)

        val moocPage = """{"code":0,"result":{"result":[{"id":7,"name":"慕课","schoolPanel":{"shortName":"ZSTU"},"termPanel":{"id":3}}],"pagination":{"pageIndex":1,"totlePageCount":1}}}"""
        val (courses, more) = MoocParser.learnedCourses(moocPage)
        assertFalse(more)
        assertEquals("ZSTU-7", courses.single().slug)
        val exams = MoocParser.exams("ZSTU-7", "慕课", "3", """{"code":0,"result":[{"id":4,"name":"期末考试","finished":false,"endTime":1767225540000}]}""", now)
        assertEquals("exam:ZSTU-7:4", exams.single().nativeId)
        assertEquals("todo", exams.single().status)
        assertEquals("notice", exams.single().urlKind)

        val listed = ChaoxingParser.courses("""{"result":1,"channelList":[{"content":{"id":"clz","cpi":"cpi1","course":{"data":[{"id":"cid","name":"高数"}]}}}]}""")
        assertEquals("cid", listed?.single()?.courseId)
        val page = """<input id="enc" value="E1"><input id="workEnc" value="W1"><input id="cpi" value="cpi1"><input id="examEnc" value="X1">"""
        val course = ChaoxingCourse("高数", "cid", "clz", "cpi1")
        assertTrue(ChaoxingParser.workUrl(course, page, "https://mooc1.chaoxing.com/x")!!.contains("enc=W1"))
        val works = ChaoxingParser.works(
            """<li data="https://mooc1.chaoxing.com/mooc2/work/view?workId=99"><p class="overHidden2">第二章作业</p><p class="status">未交</p>剩余 1 天</li><li data="https://mooc1.chaoxing.com/a?workId=3"><p class="overHidden2">章节测验</p><p class="status">未交</p></li>""",
            course,
            now,
        )
        assertEquals("cid:99", works.single().nativeId)
        assertEquals("todo", works.single().status)
        assertEquals("2026-12-18T09:00:00", works.single().dueAt)
    }

    @Test
    fun sessionReadyUsesCookiesOrHome() {
        val login = "https://www.yuketang.cn/web"
        assertEquals(login, PlatformCatalog.get("yuketang")?.loginUrl)
        assertFalse(PlatformCatalog.sessionReady("yuketang", login, ""))
        assertTrue(PlatformCatalog.sessionReady("yuketang", login, "sessionid=abc"))
        assertTrue(PlatformCatalog.sessionReady("yuketang", "https://www.yuketang.cn/v2/web/index", ""))
        assertTrue(PlatformCatalog.sessionReady("yuketang", "https://www.yuketang.cn/", "sessionid=abc"))
        assertTrue(PlatformCatalog.sessionReady("jw", "https://jwglxt.zstu.edu.cn/jwglxt/xtgl/index_initMenu.html?jsdm=xs", "JSESSIONID=1"))
        assertFalse(PlatformCatalog.sessionReady("jw", "https://sso.zstu.edu.cn/login", "JSESSIONID=1"))
        assertTrue(PlatformCatalog.sessionReady("chaoxing", "https://passport2.chaoxing.com/login", "_uid=1"))
        assertFalse(PlatformCatalog.sessionReady("mooc", "https://www.icourse163.org/member/login.htm", "foo=1"))
    }

    @Test
    fun yibanLoggedInFromRealCookiesAndClearsThem() {
        val spec = PlatformCatalog.get("yiban")!!
        assertEquals(
            setOf("yiban_user_token", "user_token", "sessionid", "yiban_id", "user_id"),
            spec.cookieNames,
        )
        assertEquals(listOf("https://www.yiban.cn/", "https://www.yooc.me/"), spec.cookieUrls)
        val header = spec.cookieNames.joinToString("; ") { "$it=present" }
        assertTrue(PlatformCatalog.loggedIn("yiban", header))
        assertTrue(PlatformCatalog.sessionReady("yiban", "https://www.yooc.me/login", "yiban_user_token=present"))
        assertTrue(PlatformCatalog.sessionReady("yiban", "https://www.yooc.me/login", "user_token=present"))
        assertFalse(PlatformCatalog.loggedIn("yiban", "yiban_uid=1; YBUID=1"))
        assertFalse(PlatformCatalog.loggedIn("yiban", "csrftoken=1; https_waf_cookie=1; Hm_lvt_x=1"))
        assertFalse(PlatformCatalog.sessionReady("yiban", "https://www.yooc.me/login", "yiban_uid=1; YBUID=1"))
        assertFalse(PlatformCatalog.loggedIn("yiban", header, cleared = true))
        val clearedHeader = header.split(';').map { it.trim() }.filter { part ->
            spec.cookieNames.none { name -> part.startsWith("$name=") }
        }.joinToString("; ")
        assertFalse(PlatformCatalog.loggedIn("yiban", clearedHeader))
        val yibanExpiry = PlatformCatalog.expireCookieHeaders("https://www.yiban.cn/", "yiban_user_token")
        assertTrue(yibanExpiry.any { it.startsWith("yiban_user_token=;") && "Max-Age=0" in it && "Domain=.yiban.cn" in it })
        val yoocExpiry = PlatformCatalog.expireCookieHeaders("https://www.yooc.me/", "sessionid")
        assertTrue(yoocExpiry.any { it.startsWith("sessionid=;") && "Domain=.yooc.me" in it })
    }

    @Test
    fun yibanLoginPageIsNotReadyUntilCookieOrRealHome() {
        assertFalse(PlatformCatalog.sessionReady("yiban", "https://www.yiban.cn/login", ""))
        assertFalse(PlatformCatalog.sessionReady("yiban", "https://www.yiban.cn/login?from=app", ""))
        assertFalse(PlatformCatalog.sessionReady("yiban", "https://www.yiban.cn/login#sms", ""))
        assertFalse(PlatformCatalog.sessionReady("yiban", "https://www.yiban.cn/login/", ""))
        assertTrue(PlatformCatalog.sessionReady("yiban", "https://www.yiban.cn/", ""))
        assertTrue(PlatformCatalog.sessionReady("yiban", "https://www.yiban.cn/?from=home", ""))
        assertTrue(PlatformCatalog.sessionReady("yiban", "https://www.yooc.me/group/10759183", ""))
        assertTrue(PlatformCatalog.sessionReady("yiban", "https://www.yooc.me/dashboard/mygroup", ""))
        assertTrue(PlatformCatalog.sessionReady("yiban", "https://www.yiban.cn/login", "yiban_user_token=present"))
        assertTrue(PlatformCatalog.sessionReady("yiban", "https://www.yooc.me/group/1", "sessionid=present"))
    }

    @Test
    fun deviceSyncRequestAndReplace() {
        val transport = RecordingTransport { request ->
            assertEquals("POST", request.method)
            assertTrue(request.url.endsWith("/api/device/sync"))
            assertEquals("secret", request.headers["X-Study-Inbox-Agent-Token"])
            assertEquals("Bearer secret", request.headers["Authorization"])
            val root = Json.parseToJsonElement(request.body!!).jsonObject
            assertEquals("android-1", root["device_id"]!!.jsonPrimitive.content)
            assertEquals("yiban", root["platform"]!!.jsonPrimitive.content)
            assertEquals("false", root["claim"]!!.jsonPrimitive.content)
            assertEquals("2026-12-17T09:00:00+08:00", root["client_time"]!!.jsonPrimitive.content)
            assertEquals("yiban:hw:1", root["items"]!!.jsonArray.single().jsonObject["id"]!!.jsonPrimitive.content)
            assertEquals("status", root["ops"]!!.jsonArray.single().jsonObject["op"]!!.jsonPrimitive.content)
            HttpResponse(
                200,
                """{"ok":true,"platform":"yiban","owner":"phone","revision":9,"server_time":"2026-12-17T09:00:05+08:00","items":[{"id":"yiban:hw:1","source":"yiban","native_id":"hw:1","type":"homework","title":"来自电脑","course":"高数","status":"todo","url_kind":"detail","source_state":"ok"}],"ignored":["yiban:hw:1"],"deleted":[],"owns_platform":true}""",
            )
        }
        val client = DeviceSyncClient(transport, { "http://192.168.1.8:8789" }, { "secret" })
        val book = LocalTaskBook(MemoryPersistence())
        book.upsertIncoming(listOf(sample(nativeId = "hw:1", title = "本地", status = "todo")), now)
        book.enqueue(org.studyinbox.mobile.core.local.PendingOp(platform = "yiban", op = "status", taskId = "yiban:hw:1", status = "done", createdAt = now))
        val request = client.requestFor("android-1", "yiban", book.platformTasks("yiban"), book.pendingOps("yiban"), millis)
        val response = client.push(request)
        book.replacePlatform("yiban", response.items, response.ignored, response.deleted, now)
        book.clearOps("yiban")
        assertEquals("来自电脑", book.platformTasks("yiban").single().title)
        assertTrue(book.visibleTasks().isEmpty())
        assertEquals("yiban:hw:1", book.ignoredEntries().single().ref)
        assertTrue(book.pendingOps().isEmpty())
    }

    @Test
    fun deviceSyncFailureDoesNotClearOps() {
        val transport = RecordingTransport { HttpResponse(500, """{"detail":"暂不可用"}""") }
        val client = DeviceSyncClient(transport, { "http://10.0.2.2:8789/web/" }, { "" })
        val error = runCatching {
            client.push(client.requestFor("android-1", "yiban", listOf(sample(nativeId = "hw:1", title = "本地", status = "todo").copy(id = "yiban:hw:1")), emptyList(), millis))
        }.exceptionOrNull() as ApiException
        assertEquals(500, error.status)
        assertTrue(transport.calls.single().headers.isEmpty())
    }

    @Test
    fun rejectsMixedPlatformSnapshotBeforeSending() {
        val transport = RecordingTransport { error("should not send") }
        val client = DeviceSyncClient(transport, { "http://127.0.0.1:8789" }, { "t" })
        val bad = sample(nativeId = "hw:1", title = "本地", status = "todo").copy(id = "jw:exam:1", source = "jw")
        val error = runCatching {
            client.push(client.requestFor("android-1", "yiban", listOf(bad), emptyList(), millis))
        }.exceptionOrNull() as ApiException
        assertEquals(ApiErrorKind.CONFIG, error.kind)
        assertTrue(transport.calls.isEmpty())
    }

    @Test
    fun phoneModelUsesLocalStoreAndPcResponse() = runBlocking {
        val book = LocalTaskBook(MemoryPersistence())
        val sessions = FakeSessions("yiban")
        val fetcher = FakeFetcher(
            FetchResult.Tasks(listOf(sample(nativeId = "hw:1", title = "本地作业", status = "todo"))),
        )
        val transport = RecordingTransport {
            HttpResponse(
                200,
                """{"ok":true,"platform":"yiban","owner":"phone","revision":3,"items":[{"id":"yiban:hw:1","source":"yiban","native_id":"hw:1","type":"homework","title":"电脑合并","status":"done","confirmed_at":"2026-12-17T08:00:00","url_kind":"detail","source_state":"ok"}],"ignored":[],"deleted":["yiban:hw:9"],"owns_platform":true}""",
            )
        }
        val model = PhoneInboxModel(
            book = book,
            sessions = sessions,
            fetcher = fetcher,
            transport = transport,
            pcSettings = { PcSettings("http://192.168.1.8:8789", "secret") },
            deviceId = "android-test",
            clockMillis = { millis },
        )
        model.syncPlatform("yiban")
        assertEquals("电脑合并", book.platformTasks("yiban").singleOrNull()?.title ?: book.visibleTasks().singleOrNull()?.title)
        assertTrue(book.visibleTasks().any { it.title == "电脑合并" && it.status == "done" })
        assertTrue(book.pendingOps("yiban").isEmpty())
        assertEquals("needs_reauth", run {
            fetcher.next = FetchResult.Failure("needs_reauth", "登录已过期，请在手机上重新登录。旧记录还在。")
            sessions.logged += "yiban"
            model.syncPlatform("yiban")
            model.state.value.adapters.first { it.platform == "yiban" }.sync?.state
        })
        assertFalse(sessions.loggedIn("yiban"))
        assertEquals("电脑合并", model.state.value.tasks.single().title)
    }

    @Test
    fun offlinePcKeepsLocalOps() = runBlocking {
        val book = LocalTaskBook(MemoryPersistence())
        book.upsertIncoming(listOf(sample(nativeId = "hw:1", title = "本地作业", status = "todo")), now)
        val sessions = FakeSessions("yiban")
        val fetcher = FakeFetcher(FetchResult.Tasks(listOf(sample(nativeId = "hw:1", title = "本地作业", status = "todo"))))
        val transport = RecordingTransport { throw TransportException(TransportKind.REFUSED) }
        val model = PhoneInboxModel(
            book, sessions, fetcher, transport,
            pcSettings = { PcSettings("http://192.168.1.8:8789", "secret") },
            deviceId = "android-test",
            clockMillis = { millis },
        )
        val id = book.visibleTasks().single().id
        assertTrue(model.setStatus(id, "done"))
        assertEquals(1, book.pendingOps("yiban").size)
        model.syncPlatform("yiban")
        assertEquals("done", book.visibleTasks().single().status)
        assertEquals(1, book.pendingOps("yiban").size)
        assertTrue(model.state.value.sync?.lines?.single()?.contains("电脑未同步") == true)
        assertTrue(model.state.value.connection is Connection.LocalOnly || model.state.value.tasks.isNotEmpty())
    }

    @Test
    fun omittedHashTaskSurvivesFailedAgentPushAndReachesEmptyPc() = runBlocking {
        val sync = HashBridgeSync()
        sync.editOffline()
        sync.rejectAgent = true
        sync.sync()
        assertEquals("Edited homework", sync.book.task(sync.id)?.title)
        assertEquals("done", sync.book.task(sync.id)?.status)
        assertEquals(AgentFileBridge.AGENT_QUEUE, sync.book.pendingOps("yiban").single().op)
        assertEquals("Original homework", sync.pcRow?.get("title")?.jsonPrimitive?.content)

        sync.rejectAgent = false
        sync.sync()
        assertEquals("Edited homework", sync.pcRow?.get("title")?.jsonPrimitive?.content)
        assertEquals("done", sync.pcRow?.get("status")?.jsonPrimitive?.content)
        assertEquals("Edited homework", sync.book.task(sync.id)?.title)
        assertTrue(sync.book.pendingOps().isEmpty())
    }

    @Test
    fun pcTombstoneDiscardsPendingHashTaskEdit() = runBlocking {
        val sync = HashBridgeSync()
        sync.editOffline()
        sync.deleted = true
        sync.sync()
        assertNull(sync.book.task(sync.id))
        assertTrue(sync.book.pendingOps().isEmpty())
        assertEquals(0, sync.agentCalls)

        sync.fetcher.next = FetchResult.Tasks(listOf(sync.original))
        sync.sync()
        assertNull(sync.book.task(sync.id))
        assertNull(sync.pcRow)
    }

    @Test
    fun legacyHashEditKeepsRowAndBothOperationsUntilIdentityIsFetchedAgain() = runBlocking {
        val sync = HashBridgeSync()
        sync.editOffline(legacy = true)
        sync.sync()
        assertNull(sync.pcRow)
        assertEquals("Edited homework", sync.book.task(sync.id)?.title)
        assertEquals("done", sync.book.task(sync.id)?.status)
        assertEquals(setOf(AgentFileBridge.AGENT_QUEUE, "status"), sync.book.pendingOps().map { it.op }.toSet())

        sync.fetcher.next = FetchResult.Tasks(listOf(sync.original))
        sync.sync()
        assertEquals("Edited homework", sync.pcRow?.get("title")?.jsonPrimitive?.content)
        assertEquals("done", sync.pcRow?.get("status")?.jsonPrimitive?.content)
        assertTrue(sync.book.pendingOps().isEmpty())
    }

    private inner class HashBridgeSync {
        val original = sample(nativeId = "", title = "Original homework", status = "todo").copy(nativeId = null)
        val id = TaskRules.prepare(original, now).id
        private val persistence = MemoryPersistence()
        var book = LocalTaskBook(persistence)
            private set
        val fetcher = FakeFetcher(FetchResult.Tasks(listOf(original)))
        var pcRow: JsonObject? = null
            private set
        var agentCalls = 0
            private set
        var rejectAgent = false
        var deleted = false
        private var address = ""
        private val transport = RecordingTransport { request ->
            val body = Json.parseToJsonElement(request.body!!).jsonObject
            if (request.url.endsWith("/api/device/sync")) {
                val item = body.getValue("items").jsonArray.singleOrNull()?.jsonObject
                if (item != null) {
                    assertEquals(id, item.getValue("id").jsonPrimitive.content)
                    assertEquals(original.title, item.getValue("title").jsonPrimitive.content)
                    if (!deleted) pcRow = item
                }
                val ops = body.getValue("ops").jsonArray
                if (ops.isNotEmpty() && !deleted) {
                    val row = checkNotNull(pcRow) { "PC cannot apply status before the target exists" }
                    val op = ops.single().jsonObject
                    assertEquals(id, op.getValue("id").jsonPrimitive.content)
                    assertEquals("done", op.getValue("status").jsonPrimitive.content)
                    pcRow = JsonObject(row + ("status" to op.getValue("status")))
                }
                val items = pcRow?.toString().orEmpty()
                val tombstones = if (deleted) "\"$id\"" else ""
                HttpResponse(200, """{"ok":true,"platform":"yiban","owner":"phone","revision":1,"items":[$items],"ignored":[],"deleted":[$tombstones],"owns_platform":true}""")
            } else {
                assertTrue(request.url.endsWith("/api/agent/v2/apply"))
                agentCalls++
                val row = pcRow
                when {
                    row == null -> HttpResponse(422, """{"detail":{"code":"not_found"}}""")
                    rejectAgent -> HttpResponse(503, """{"detail":"Try again"}""")
                    else -> {
                        val op = body.getValue("operations").jsonArray.single().jsonObject
                        assertEquals(id, op.getValue("id").jsonPrimitive.content)
                        val saved = JsonObject(row + op.getValue("fields").jsonObject)
                        pcRow = saved
                        HttpResponse(200, """{"ok":true,"results":[{"after":$saved}]}""")
                    }
                }
            }
        }

        suspend fun editOffline(legacy: Boolean = false) {
            sync()
            assertTrue(AgentFileBridge(book).execute(
                """{"version":1,"dry_run":false,"operations":[{"op":"task.update","id":"$id","fields":{"title":"Edited homework","status":"done"}}]}""",
                now,
            ).ok)
            assertEquals(2, book.pendingCount())
            if (legacy) {
                val tables = persistence.load()
                tables.meta.clear()
                persistence.save(tables)
            }
            book = LocalTaskBook(persistence)
            fetcher.next = FetchResult.Tasks(emptyList())
            address = "http://192.0.2.1:8789"
        }

        suspend fun sync() {
            PhoneInboxModel(book, FakeSessions("yiban"), fetcher, transport, { PcSettings(address, "") },
                "android-test", { millis }).syncPlatform("yiban")
        }
    }

    @Test
    fun deviceSyncDropsCourseAndKeepsItsLocalOp() = runBlocking {
        val book = LocalTaskBook(MemoryPersistence())
        val courseId = "yuketang:course:12"
        val homeworkId = "yuketang:todo:12:88"
        val examId = "yuketang:exam:1"
        val noticeId = "yuketang:notice:1"
        book.ignore("task", courseId, now)
        book.enqueue(PendingOp(platform = "yuketang", op = "status", taskId = courseId, status = "done", createdAt = now))
        book.enqueue(PendingOp(platform = "yuketang", op = "status", taskId = homeworkId, status = "done", createdAt = now))
        book.enqueue(PendingOp(platform = "yuketang", op = "ignore", taskId = examId, createdAt = now))
        book.enqueue(PendingOp(platform = "yuketang", op = "delete", taskId = noticeId, createdAt = now))
        book.enqueue(PendingOp(platform = "yuketang", op = "delete", taskId = "yuketang:gone:1", createdAt = now))
        val transport = RecordingTransport { request ->
            val root = Json.parseToJsonElement(request.body!!).jsonObject
            val sent = root["items"]!!.jsonArray.map { it.jsonObject }
            assertEquals(setOf("homework", "exam", "notice"), sent.map { it["type"]!!.jsonPrimitive.content }.toSet())
            assertTrue(sent.none { it["id"]!!.jsonPrimitive.content == courseId })
            val opIds = root["ops"]!!.jsonArray.map { it.jsonObject["id"]!!.jsonPrimitive.content }.toSet()
            assertEquals(setOf(homeworkId, examId, noticeId, "yuketang:gone:1"), opIds)
            HttpResponse(
                200,
                """{"ok":true,"platform":"yuketang","owner":"phone","revision":4,"items":[
                  {"id":"$homeworkId","source":"yuketang","native_id":"todo:12:88","type":"homework","title":"电脑作业","course":"英语","status":"todo","url_kind":"detail","source_state":"ok"},
                  {"id":"$examId","source":"yuketang","native_id":"exam:1","type":"exam","title":"电脑考试","course":"英语","status":"todo","url_kind":"notice","source_state":"ok"},
                  {"id":"$noticeId","source":"yuketang","native_id":"notice:1","type":"notice","title":"电脑通知","course":"英语","status":"unknown","url_kind":"notice","source_state":"ok"}
                ],"ignored":[],"deleted":["$courseId"],"owns_platform":true}""",
            )
        }
        val model = PhoneInboxModel(
            book = book,
            sessions = FakeSessions("yuketang"),
            fetcher = FakeFetcher(
                FetchResult.Tasks(
                    listOf(
                        sample(source = "yuketang", nativeId = "course:12", title = "英语课", status = "unknown", type = "course", dueAt = null),
                        sample(source = "yuketang", nativeId = "todo:12:88", title = "本地作业", status = "todo"),
                        sample(source = "yuketang", nativeId = "exam:1", title = "本地考试", status = "todo", type = "exam"),
                        sample(source = "yuketang", nativeId = "notice:1", title = "本地通知", status = "unknown", type = "notice", dueAt = null),
                    ),
                ),
            ),
            transport = transport,
            pcSettings = { PcSettings("http://127.0.0.1:8787", "secret") },
            deviceId = "android-test",
            clockMillis = { millis },
        )
        model.syncPlatform("yuketang")
        val left = book.platformTasks("yuketang").associateBy { it.id }
        assertEquals(setOf(courseId, homeworkId, examId, noticeId), left.keys)
        assertEquals("英语课", left[courseId]!!.title)
        assertEquals("course", left[courseId]!!.type)
        assertEquals("电脑作业", left[homeworkId]!!.title)
        assertEquals("电脑考试", left[examId]!!.title)
        assertEquals("电脑通知", left[noticeId]!!.title)
        assertEquals(courseId, book.ignoredEntries().single().ref)
        assertEquals(listOf(courseId), book.pendingOps("yuketang").map { it.taskId })
        assertTrue(model.state.value.sync?.lines?.single()?.contains("已同步到电脑") == true)
    }

    @Test
    fun worksWithoutPcAddress() = runBlocking {
        val book = LocalTaskBook(MemoryPersistence())
        val transport = RecordingTransport { error("network") }
        val model = PhoneInboxModel(
            book,
            FakeSessions(),
            FakeFetcher(FetchResult.Failure("error", "不应抓取")),
            transport,
            pcSettings = { PcSettings("", "") },
            deviceId = "android-test",
            clockMillis = { millis },
        )
        model.bootstrap()
        assertTrue(model.state.value.connection is Connection.LocalOnly)
        assertEquals(LoadPhase.Ready, model.state.value.tasksPhase)
        assertTrue(transport.calls.isEmpty())
        assertEquals(5, model.state.value.adapters.size)
    }

    @Test
    fun syncSnapshotSeparatesPlatformCompletionFromExplicitReopen() {
        val book = LocalTaskBook(MemoryPersistence())
        val observed = sample(nativeId = "hw:1", title = "平台作业", status = "done")
            .copy(id = "yiban:hw:1", dueAt = null)
        book.upsertIncoming(listOf(observed), now)
        assertTrue(book.platformTasks("yiban").isEmpty())
        assertEquals("done", book.platformSnapshot("yiban", listOf(observed), now).single().status)

        book.replacePlatform(
            "yiban", listOf(observed.copy(status = "todo")), emptyList(), emptyList(), now,
            statusOverrides = listOf(observed.id),
        )
        book.upsertIncoming(listOf(observed), now)
        assertEquals("todo", book.platformTasks("yiban").single().status)
        assertEquals("done", book.platformSnapshot("yiban", listOf(observed), now).single().status)
    }

    @Test
    fun probePcRequiresAuthorizedProtectedEndpointBeforeReportingOnline() = runBlocking {
        val secret = "android-probe-secret"
        var settings = PcSettings("http://192.168.1.8:8789", "")
        val transport = RecordingTransport { request ->
            when (request.url.substringAfter("http://192.168.1.8:8789")) {
                "/api/health" -> HttpResponse(200, """{"ok":true}""")
                "/api/device/overview" -> {
                    val direct = request.headers["X-Study-Inbox-Agent-Token"]
                    val bearer = request.headers["Authorization"]
                    when {
                        direct.isNullOrBlank() && bearer.isNullOrBlank() ->
                            HttpResponse(401, """{"detail":{"code":"unauthorized","message":"missing"}}""")
                        direct == secret && bearer == "Bearer $secret" ->
                            HttpResponse(200, """{"ok":true,"revision":5}""")
                        else ->
                            HttpResponse(403, """{"detail":{"code":"forbidden","message":"invalid"}}""")
                    }
                }
                "/api/revision" -> HttpResponse(200, """{"rev":2,"store_version":5}""")
                else -> HttpResponse(404, """{"detail":"not found"}""")
            }
        }
        val model = PhoneInboxModel(
            LocalTaskBook(MemoryPersistence()), FakeSessions(), FakeFetcher(FetchResult.Tasks(emptyList())),
            transport, { settings }, "android-test",
        )

        model.onPcChanged()
        val missingConn = model.state.value.connection
        assertTrue(missingConn is Connection.Offline)
        assertTrue((missingConn as Connection.Offline).message.contains("需要同步令牌"))

        settings = PcSettings("http://192.168.1.8:8789", "wrong")
        model.onPcChanged()
        val invalidConn = model.state.value.connection
        assertTrue(invalidConn is Connection.Offline)
        assertTrue((invalidConn as Connection.Offline).message.contains("同步令牌无效"))

        settings = PcSettings("http://192.168.1.8:8789", secret)
        model.onPcChanged()
        val onlineConn = model.state.value.connection
        assertTrue(onlineConn is Connection.Online)
        assertEquals(5L, (onlineConn as Connection.Online).report.storeVersion)
        assertTrue(transport.calls.any {
            it.url.endsWith("/api/device/overview") &&
                it.headers["X-Study-Inbox-Agent-Token"] == secret &&
                it.headers["Authorization"] == "Bearer $secret"
        })
    }

    private fun sample(
        source: String = "yiban",
        nativeId: String,
        title: String,
        status: String,
        type: String = "homework",
        dueAt: String? = "2026-12-20T23:59:00",
        startAt: String? = null,
    ) = StudyTask(
        id = "",
        source = source,
        nativeId = nativeId,
        type = type,
        title = title,
        course = "高数",
        startAt = startAt,
        dueAt = dueAt,
        status = status,
        url = "https://example.test/$nativeId",
        urlKind = "detail",
        sourceState = "ok",
        lastSyncedAt = now,
    )
}

private class FakeSessions(vararg initial: String) : PlatformSessions {
    val logged = initial.toMutableSet()
    override fun loggedIn(platform: String) = platform in logged
    override fun markLoggedIn(platform: String) { logged += platform }
    override fun markLoggedOut(platform: String) { logged -= platform }
}

private class FakeFetcher(var next: FetchResult) : PlatformFetcher {
    override fun fetch(platform: String, now: String): FetchResult = next
}

private class RecordingTransport(private val handler: (HttpRequest) -> HttpResponse) : HttpTransport {
    val calls = mutableListOf<HttpRequest>()
    override fun execute(request: HttpRequest): HttpResponse {
        calls += request
        return handler(request)
    }
}
