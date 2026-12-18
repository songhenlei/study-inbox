package org.studyinbox.mobile.core

import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.*
import org.junit.Test
import java.time.LocalDate

class DeviceOverviewTest {
    private val requests = mutableListOf<HttpRequest>()
    private var response = HttpResponse(200, fixture)
    private val client = DeviceOverviewClient(object : HttpTransport {
        override fun execute(request: HttpRequest): HttpResponse {
            requests += request
            return response
        }
    }, "http://192.168.1.8:8789/web/", " test-token ")

    @Test
    fun refreshCommitsOnlySuccessfulValidSnapshots() {
        var cached: DeviceOverview? = null
        client.refresh("2026-12-17T16:00:00") { cached = it }
        val previous = checkNotNull(cached)
        assertEquals("2026-12-17T16:00:00", previous.fetchedAt)
        assertEquals("0", previous.payload.obj("innovation_credits")!!.rows("items").single().text("earned"))
        assertTrue(previous.payload.rows("grades").single().flag("ignored"))
        assertEquals("http://192.168.1.8:8789/api/device/overview", requests.single().url)
        assertEquals(pcTokenHeaders("test-token"), requests.single().headers)
        response = HttpResponse(404, "{}")
        val old = assertThrows(ApiException::class.java) { client.refresh("later") { cached = it } }
        assertEquals("电脑端版本太旧，请更新电脑端", old.message)
        assertSame(previous, cached)
        response = HttpResponse(200, """{"ok":true,"schedule":[]}""")
        assertThrows(ApiException::class.java) { client.refresh("later") { cached = it } }
        assertSame(previous, cached)
        response = HttpResponse(503, "{}")
        assertThrows(ApiException::class.java) { client.refresh("later") { cached = it } }
        assertSame(previous, cached)
    }

    @Test
    fun mapsAlternateCoursesAndSplitsCrossMidnightInBeijing() {
        val overview = DeviceOverview.decode(fixture, "now")
        val monday = LocalDate.parse("2026-12-14")
        val blocks = overview.weekBlocks(monday)
        assertEquals(2, overview.termWeek(monday))
        val course = blocks.single { it.kind == "course" }
        assertEquals(listOf(0, 480, 585), listOf(course.day, course.start, course.end))
        assertEquals("分周备注", course.row.text("note"))
        val events = blocks.filter { it.kind == "schedule" }
        val event = events.first()
        val nextDay = events.last()
        assertEquals(0, nextDay.start)
        assertEquals(1, nextDay.day)
        assertEquals(listOf(0, 1410, 1440), listOf(event.day, event.start, event.end))
        assertEquals("自定义备注", event.row.text("note"))
        val exam = blocks.single { it.kind == "exam" }
        assertEquals(listOf(3, 540, 660), listOf(exam.day, exam.start, exam.end))
        assertTrue(overview.weekBlocks(monday.plusWeeks(1)).isEmpty())
    }

    @Test
    fun automaticTermStartsOnTheWeekOfItsCalendarDate() {
        val overview = DeviceOverview.decode(fixture.replace("2026-12-07", "2026-12-08"), "now")
        assertEquals(1, overview.termWeek(LocalDate.parse("2026-12-07")))
        assertEquals(2, overview.termWeek(LocalDate.parse("2026-12-14")))
    }

    @Test
    fun writesAndExportUsePcPathsAndBothTokenHeaders() {
        val fields = buildJsonObject { put("note", "示例") }
        client.grade("线性代数 & A", restore = false)
        client.grade("线性代数 & A", restore = true)
        client.saveSchedule(null, fields)
        client.saveSchedule(12, fields)
        client.deleteSchedule(12)
        response = HttpResponse(200, "BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n")
        assertTrue(client.export().endsWith("END:VCALENDAR\r\n"))
        assertEquals(listOf("POST", "DELETE", "POST", "PATCH", "DELETE", "GET"), requests.map { it.method })
        assertEquals(listOf("/api/ignore", "/api/ignore", "/api/schedule", "/api/schedule/12",
            "/api/schedule/12", "/api/export/schedule.ics"), requests.map { java.net.URI(it.url).path })
        assertTrue(requests[1].url.endsWith("course=%E7%BA%BF%E6%80%A7%E4%BB%A3%E6%95%B0+%26+A"))
        assertEquals(fields.toString(), requests[2].body)
        assertTrue(requests.all { it.headers["X-Study-Inbox-Agent-Token"] == "test-token" &&
            it.headers["Authorization"] == "Bearer test-token" })
        assertTrue(requests.none { request -> request.headers.keys.any { it.equals("Origin", ignoreCase = true) } })
        assertFalse(requests.first().retryConnectionFailure)
    }

    @Test
    fun importsPdfWithOriginalFilenameAndBinaryMultipart() {
        val pdf = "%PDF-1.7\r\n".toByteArray() + byteArrayOf(0, -1, 42)
        response = HttpResponse(200, """{"count":16}""")
        assertEquals(16, client.importTimetable("教务 日程.pdf", pdf))
        val request = requests.single()
        assertEquals("POST", request.method)
        assertEquals("http://192.168.1.8:8789/api/timetable/import", request.url)
        assertEquals("test-token", request.headers["X-Study-Inbox-Agent-Token"])
        assertEquals("Bearer test-token", request.headers["Authorization"])
        assertFalse(request.retryConnectionFailure)
        val contentType = request.headers.getValue("Content-Type")
        assertTrue(contentType.startsWith("multipart/form-data; boundary="))
        val boundary = contentType.substringAfter("boundary=")
        assertTrue(boundary.isNotBlank())
        val opening = ("--$boundary\r\n" +
            "Content-Disposition: form-data; name=\"file\"; filename=\"教务 日程.pdf\"\r\n" +
            "Content-Type: application/pdf\r\n\r\n").toByteArray()
        assertArrayEquals(opening + pdf + "\r\n--$boundary--\r\n".toByteArray(), request.binaryBody)
    }

    @Test
    fun mapsTimetableErrorsAndRejectsInvalidCounts() {
        val pdf = "%PDF-1.7".toByteArray()
        for (status in listOf(404, 413, 422, 503)) {
            response = HttpResponse(status, """{"detail":"电脑返回的中文说明"}""")
            val error = assertThrows(ApiException::class.java) { client.importTimetable("test.pdf", pdf) }
            assertEquals(status, error.status)
            assertEquals("电脑返回的中文说明", error.message)
        }
        response = HttpResponse(404, """{"detail":"Not Found"}""")
        assertEquals("电脑端版本太旧，请更新电脑端",
            assertThrows(ApiException::class.java) { client.importTimetable("test.pdf", pdf) }.message)
        for (body in listOf("{}", """{"count":-1}""", """{"count":"无"}""")) {
            response = HttpResponse(200, body)
            assertEquals(ApiErrorKind.PARSE,
                assertThrows(ApiException::class.java) { client.importTimetable("test.pdf", pdf) }.kind)
        }
    }

    @Test
    fun rejectsNonPdfOversizeAndMissingAddressAndMapsNetworkFailure() {
        val pdf = "%PDF-1.7".toByteArray()
        val oversizedMultipart = pdf.copyOf(TIMETABLE_PDF_LIMIT)
        for (bytes in listOf("text".toByteArray(), ByteArray(TIMETABLE_PDF_LIMIT + 1), oversizedMultipart)) {
            assertEquals(ApiErrorKind.CONFIG,
                assertThrows(ApiException::class.java) { client.importTimetable("test.pdf", bytes) }.kind)
        }
        assertTrue(requests.isEmpty())
        val broken = object : HttpTransport {
            override fun execute(request: HttpRequest): HttpResponse = throw TransportException(TransportKind.REFUSED)
        }
        assertEquals(PC_ADDRESS_REQUIRED, assertThrows(ApiException::class.java) {
            DeviceOverviewClient(broken, "", "").importTimetable("test.pdf", pdf)
        }.message)
        assertEquals(ApiErrorKind.NETWORK, assertThrows(ApiException::class.java) {
            DeviceOverviewClient(broken, "http://127.0.0.1:8789", "").importTimetable("test.pdf", pdf)
        }.kind)
    }

    @Test
    fun lanWriteRejectionDistinguishesMissingTokenFromRejectedToken() {
        val transport = object : HttpTransport {
            override fun execute(request: HttpRequest): HttpResponse {
                return if (request.headers.isEmpty()) {
                    HttpResponse(401, """{"detail":{"code":"unauthorized"}}""")
                } else {
                    assertEquals(pcTokenHeaders("wrong-token"), request.headers)
                    HttpResponse(403, """{"detail":{"code":"forbidden"}}""")
                }
            }
        }
        val fields = buildJsonObject { put("title", "示例日程") }
        val missing = assertThrows(ApiException::class.java) {
            DeviceOverviewClient(transport, "http://192.168.1.8:8789", " ").saveSchedule(null, fields)
        }
        assertEquals(401, missing.status)
        assertEquals("请在设置 → 连接电脑填写同步令牌后重试", missing.message)
        val rejected = assertThrows(ApiException::class.java) {
            DeviceOverviewClient(transport, "http://192.168.1.8:8789", "wrong-token").saveSchedule(null, fields)
        }
        assertEquals(403, rejected.status)
        assertTrue(rejected.message.orEmpty().contains("请检查设置中的同步令牌"))
    }

    companion object {
        private val fixture = """
            {
              "ok":true,"revision":123,"generated_at":"2026-12-17T15:20:00",
              "term":{"manual":false,"calendar":{"start":"2026-12-07"},"times":["08:00","09:00"],"duration":45},
              "timetable":[{"name":"高数","day":1,"start":1,"end":2,"week_numbers":[1],"note":"首周",
                "alternates":[{"week_numbers":[2],"note":"分周备注"}]}],
              "schedule":[{"id":12,"title":"活动","start_at":"2026-12-14T23:30",
                "end_at":"2026-12-15T01:30","note":"自定义备注"}],
              "exams":[{"id":"jw:exam","title":"考试","start_at":"2026-12-17T01:00Z","due_at":null}],
              "grades":[{"source":"jw","course":"高数","score":95,"ignored":true}],
              "academic_summary":{"summary":{"gpa":3.8,"earned_credits":90,"required_credits":160}},
              "innovation_credits":{"items":[{"category":"实践","required":4,"earned":0,"returned":null}]},
              "online_courses":{"courses":[{"name":"示例","items_total":2,"items_done":1,"chapters":[]}]}
            }
        """.trimIndent()
    }
}
