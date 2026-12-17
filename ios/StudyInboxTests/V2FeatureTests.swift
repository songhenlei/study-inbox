import Foundation
import XCTest
@testable import StudyInbox

private final class MemorySecretStore: AgentSecretStore {
    var value: String?
    func readKey() -> String? { value }
    func saveKey(_ key: String) -> Bool { value = key; return true }
    func deleteKey() { value = nil }
}

private final class MockAgentTransport: AgentLLMTransport {
    var responses: [(Int, String)] = []
    var capturedRequests: [URLRequest] = []

    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        capturedRequests.append(request)
        guard !responses.isEmpty else {
            throw AgentError.network
        }
        let (status, body) = responses.removeFirst()
        let url = request.url ?? URL(string: "https://example.invalid/v1/chat/completions")!
        let http = HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: nil)!
        return (Data(body.utf8), http)
    }
}

final class V2FeatureTests: XCTestCase {
    private let now = "2026-12-17T15:20:00"

    func testOverviewDecodeAndCacheRoundTrip() throws {
        let json = #"""
        {
          "ok": true,
          "revision": 42,
          "generated_at": "2026-12-17T15:20:00",
          "term": {
            "configured": true,
            "manual": true,
            "start": "2026-09-07",
            "weeks": 18,
            "times": ["08:00","08:55","09:55","10:50","11:45","13:30","14:25","15:20","16:15","18:30","19:25","20:20"],
            "duration": 45,
            "calendar": {"start": "2026-09-07", "end": "2027-01-10", "weeks": 18, "current_week": 15}
          },
          "timetable": [
            {
              "id": 7,
              "day": 2,
              "start": 1,
              "end": 2,
              "name": "高等数学",
              "weeks": "1-16周",
              "week_numbers": [1, 2, 15],
              "room": "2教201",
              "teacher": "张老师",
              "credit": 4.5,
              "note": "带习题册",
              "alternates": [
                {"weeks": "17周", "teacher": "李老师", "week_numbers": [17], "note": "期末复习"}
              ]
            }
          ],
          "schedule": [
            {
              "id": 9,
              "title": "组会讨论",
              "start_at": "2026-12-16T14:00:00",
              "end_at": "2026-12-16T15:30:00",
              "location": "实验楼302",
              "note": "准备演示文稿",
              "source": "manual"
            }
          ],
          "exams": [
            {
              "id": "jw:exam:1",
              "title": "高数期末",
              "course": "高等数学",
              "start_at": "2026-12-18T09:00:00",
              "due_at": null,
              "status": "todo",
              "url": "https://example.invalid/exam/1"
            }
          ],
          "grades": [
            {"source": "jw", "course": "高等数学", "score": "92", "max_score": "100", "gpa": "4.2", "credit": "4.5", "ignored": false},
            {"source": "jw", "course": "体育", "score": "85", "ignored": true}
          ],
          "academic_summary": {
            "source": "jw",
            "source_label": "教务官方",
            "summary": {"gpa": "3.85", "earned_credits": "78.5", "required_credits": "160", "scope": "全部学期", "fetched_at": "2026-12-17T10:00:00"}
          },
          "innovation_credits": {
            "source": "jw",
            "status": "ok",
            "fetched_at": "2026-12-17T10:00:00",
            "items": [
              {"category": "学科竞赛", "required": "2", "earned": "0", "returned": null}
            ]
          },
          "online_courses": {
            "generated_at": "2026-12-17T10:00:00",
            "courses": [
              {
                "source": "chaoxing",
                "course_id": "c1",
                "name": "形势与政策",
                "chapter_count": 3,
                "items_total": 10,
                "items_done": 4,
                "next": {"chapter_no": 2, "kind": "video", "title": "第二讲视频", "status": "todo"},
                "chapters": [{"no": 1, "title": "导论", "items": [{"kind": "video", "title": "1.1", "status": "done"}]}]
              }
            ]
          }
        }
        """#

        let decoded = try JSONDecoder().decode(OverviewResponse.self, from: Data(json.utf8))
        XCTAssertTrue(decoded.ok)
        XCTAssertEqual(decoded.revision, 42)
        XCTAssertEqual(decoded.timetable.first?.note, "带习题册")
        XCTAssertEqual(decoded.timetable.first?.credit, "4.5")
        XCTAssertEqual(decoded.schedule.first?.note, "准备演示文稿")
        XCTAssertEqual(decoded.grades.count, 2)
        XCTAssertEqual(decoded.grades.last?.ignored, true)
        XCTAssertEqual(decoded.academic_summary?.summary?.gpa, "3.85")

        let item = try XCTUnwrap(decoded.innovation_credits?.items.first)
        XCTAssertEqual(InnovationCreditItem.displayCell(item.earned), "0")
        XCTAssertEqual(InnovationCreditItem.displayCell(item.returned), "—")
        XCTAssertEqual(decoded.online_courses?.courses.first?.progressPercent, 40)

        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        let cache = OverviewCache(url: dir.appendingPathComponent("overview.json"))
        try cache.save(CachedOverview(overview: decoded, cachedAt: now))
        let loaded = try XCTUnwrap(cache.load())
        XCTAssertEqual(loaded.cachedAt, now)
        XCTAssertEqual(loaded.overview.revision, 42)
        XCTAssertEqual(loaded.overview.timetable.first?.note, "带习题册")
    }

    func testTermScheduleMappingNotesAndExamFallback() throws {
        let termPayload = TermPayload(
            configured: true,
            manual: true,
            start: "2026-09-07",
            weeks: 18,
            times: ResolvedTerm.defaultTimes,
            duration: 45,
            calendar: nil
        )
        let term = TermScheduleLogic.resolveTerm(termPayload)
        let dec17 = try XCTUnwrap(TermScheduleLogic.parseDateOnly("2026-12-17"))
        XCTAssertEqual(TermScheduleLogic.currentWeek(for: dec17, term: term), 15)

        let range = try XCTUnwrap(TermScheduleLogic.periodTimeRange(start: 1, end: 2, term: term))
        XCTAssertEqual(range.startMinutes, 480) // 08:00
        XCTAssertEqual(range.endMinutes, 580)   // 08:55 + 45 = 09:40

        let course = TimetableRow(
            entryID: 1,
            day: 2,
            start: 1,
            end: 2,
            name: "高数",
            weeks: "1-15周",
            week_numbers: [15],
            room: "2教201",
            teacher: "张老师",
            note: "带课本",
            alternates: [TimetableAlternate(weeks: "16周", teacher: "李老师", week_numbers: [16], note: "复习课")]
        )
        let event = ScheduleEvent(
            id: 10,
            title: "研讨",
            start_at: "2026-12-16T14:00:00",
            end_at: "2026-12-16T15:30:00",
            location: "图书馆",
            note: "带笔记本",
            source: "manual",
            created_at: nil,
            updated_at: nil
        )
        let examWithoutDue = OverviewExam(
            id: "ex1",
            title: "高数期末",
            course: "高数",
            start_at: "2026-12-18T09:00:00",
            due_at: nil,
            status: "todo",
            url: nil
        )
        let examWithLaterDue = OverviewExam(
            id: "ex2",
            title: "物理期末",
            course: "大学物理",
            start_at: "2026-12-18T14:00:00",
            due_at: "2026-12-18T16:30:00",
            status: "todo",
            url: nil
        )

        let w15Blocks = TermScheduleLogic.blocks(
            forWeek: 15,
            term: term,
            timetable: [course],
            schedule: [event],
            exams: [examWithoutDue, examWithLaterDue]
        )
        XCTAssertEqual(w15Blocks.count, 4)

        let courseBlock = try XCTUnwrap(w15Blocks.first { $0.kind == .course })
        XCTAssertEqual(courseBlock.note, "带课本")

        let schedBlock = try XCTUnwrap(w15Blocks.first { $0.kind == .schedule })
        XCTAssertEqual(schedBlock.dayIndex, 3) // 2026-12-16 is Wednesday
        XCTAssertEqual(schedBlock.note, "带笔记本")

        let ex1Block = try XCTUnwrap(w15Blocks.first { $0.exam?.id == "ex1" })
        XCTAssertEqual(ex1Block.startMinutes, 540) // 09:00
        XCTAssertEqual(ex1Block.endMinutes, 660)   // +120 min -> 11:00

        let ex2Block = try XCTUnwrap(w15Blocks.first { $0.exam?.id == "ex2" })
        XCTAssertEqual(ex2Block.startMinutes, 840) // 14:00
        XCTAssertEqual(ex2Block.endMinutes, 990)   // 16:30

        let w16Blocks = TermScheduleLogic.blocks(forWeek: 16, term: term, timetable: [course], schedule: [], exams: [])
        XCTAssertEqual(w16Blocks.first?.note, "复习课")
    }

    func testPCClientURLAuthAndRedaction() throws {
        let root = try PCClient.rootURL(from: "192.168.1.8:8789")
        XCTAssertEqual(root.absoluteString, "http://192.168.1.8:8789")
        XCTAssertEqual(PCClient.webURL(from: "http://192.168.1.8:8789")?.absoluteString, "http://192.168.1.8:8789/web/")
        XCTAssertThrowsError(try PCClient.rootURL(from: "   ")) { error in
            XCTAssertEqual(error as? PCClientError, .missingAddress)
        }
        XCTAssertThrowsError(try PCClient.rootURL(from: "ftp://192.168.1.8")) { error in
            XCTAssertEqual(error as? PCClientError, .invalidAddress)
        }

        var req = URLRequest(url: root)
        PCClient.applyToken("tok-secret-123", to: &req)
        XCTAssertEqual(req.value(forHTTPHeaderField: "X-Study-Inbox-Agent-Token"), "tok-secret-123")
        XCTAssertEqual(req.value(forHTTPHeaderField: "Authorization"), "Bearer tok-secret-123")

        let leakData = Data(#"{"detail":"bad token tok-secret-123"}"#.utf8)
        let detail = PCClient.extractErrorDetail(from: leakData, secret: "tok-secret-123")
        XCTAssertEqual(detail, "bad token [已隐藏]")
    }

    func testAgentConfigValidationAndDeepSeekReasoningEffort() throws {
        XCTAssertTrue(AgentConfigValidator.shouldUseLowReasoningEffort(baseURL: "https://api.deepseek.com/v1", model: "chat"))
        XCTAssertTrue(AgentConfigValidator.shouldUseLowReasoningEffort(baseURL: "https://openrouter.ai/api/v1", model: "deepseek/deepseek-r1"))
        XCTAssertFalse(AgentConfigValidator.shouldUseLowReasoningEffort(baseURL: "https://api.openai.com/v1", model: "gpt-4o-mini"))

        XCTAssertEqual(
            AgentConfigValidator.endpointURL(from: "https://api.deepseek.com/v1/")?.absoluteString,
            "https://api.deepseek.com/v1/chat/completions"
        )
        XCTAssertEqual(
            AgentConfigValidator.endpointURL(from: "https://api.deepseek.com/v1/chat/completions")?.absoluteString,
            "https://api.deepseek.com/v1/chat/completions"
        )

        XCTAssertThrowsError(try AgentConfigValidator.validate(baseURL: "ftp://bad.invalid", model: "m", inputKey: "sk-1", existingKey: nil)) { error in
            XCTAssertEqual(error as? AgentConfigError, .invalidBaseURL)
        }
        XCTAssertThrowsError(try AgentConfigValidator.validate(baseURL: "https://api.openai.com/v1", model: "  ", inputKey: "sk-1", existingKey: nil)) { error in
            XCTAssertEqual(error as? AgentConfigError, .emptyModel)
        }
        XCTAssertNoThrow(try AgentConfigValidator.validate(baseURL: "https://api.openai.com/v1", model: "gpt-4o", inputKey: "sk-key", existingKey: nil))

        let suite = UserDefaults(suiteName: "test.agent.\(UUID().uuidString)")!
        let secrets = MemorySecretStore()
        let store = AgentConfigStore(defaults: suite, secretStore: secrets)
        let saved = try store.save(baseURL: "https://api.deepseek.com/v1/", model: "deepseek-chat", inputKey: "sk-demo-999")
        XCTAssertEqual(saved.baseURL, "https://api.deepseek.com/v1")
        XCTAssertTrue(saved.keySaved)
        XCTAssertEqual(secrets.value, "sk-demo-999")

        // Updating model with blank key keeps existing saved key
        let updated = try store.save(baseURL: "https://api.deepseek.com/v1", model: "deepseek-reasoner", inputKey: "")
        XCTAssertEqual(updated.model, "deepseek-reasoner")
        XCTAssertTrue(updated.keySaved)
        XCTAssertEqual(secrets.value, "sk-demo-999")
    }

    func testAgentRequestBodyAndResponseParsing() throws {
        let deepseekBody = AgentClient.buildRequestBody(
            model: "deepseek-chat",
            baseURL: "https://api.deepseek.com/v1",
            messages: [],
            tools: AgentClient.toolDefinitions(),
            allowTools: true
        )
        XCTAssertEqual(deepseekBody["reasoning_effort"], .string("low"))
        XCTAssertEqual(deepseekBody["tool_choice"], .string("auto"))

        let openaiBody = AgentClient.buildRequestBody(
            model: "gpt-4o-mini",
            baseURL: "https://api.openai.com/v1",
            messages: [],
            tools: AgentClient.toolDefinitions(),
            allowTools: false
        )
        XCTAssertNil(openaiBody["reasoning_effort"])
        XCTAssertEqual(openaiBody["tool_choice"], .string("none"))

        let responseJSON = #"""
        {
          "choices": [
            {
              "message": {
                "role": "assistant",
                "content": "echo sk-secret-abc",
                "tool_calls": [
                  {
                    "id": "call_1",
                    "type": "function",
                    "function": {
                      "name": "get_state",
                      "arguments": "{}"
                    }
                  }
                ]
              }
            }
          ]
        }
        """#
        let parsed = try AgentClient.parseCompletionMessage(from: Data(responseJSON.utf8), secrets: ["sk-secret-abc"])
        XCTAssertEqual(parsed.content, "echo [已隐藏]")
        XCTAssertEqual(parsed.toolCalls.count, 1)
        XCTAssertEqual(parsed.toolCalls.first?.name, "get_state")

        XCTAssertEqual(AgentClient.mapHTTPStatus(401), .unauthorized)
        XCTAssertEqual(AgentClient.mapHTTPStatus(403), .unauthorized)
        XCTAssertEqual(AgentClient.mapHTTPStatus(429), .rateLimited)
        XCTAssertEqual(AgentClient.mapHTTPStatus(503), .serverUnavailable)
        XCTAssertNil(AgentClient.mapHTTPStatus(200))
    }

    func testAgentTaskOpsValidationDryRunPendingAndRollback() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = try TaskStore(url: dir.appendingPathComponent("tasks.db"))

        var initial = TaskState()
        let existing = StudyTask("yiban", "hw1", "homework", "原作业", course: "高数", status: "todo", now: now)
        initial.ingest([existing])
        try store.save(initial)

        // Unknown field rejected
        let badFieldOp: [JSONValue] = [
            .object([
                "op": .string("task.add"),
                "entry": .object(["title": .string("新作业"), "type": .string("homework"), "source": .string("yiban")])
            ])
        ]
        XCTAssertThrowsError(try AgentTaskOps.dryRun(operations: badFieldOp, on: initial, now: now))

        // Mutually exclusive due_at & due_date_hint rejected
        let badDueOp: [JSONValue] = [
            .object([
                "op": .string("task.add"),
                "entry": .object([
                    "title": .string("新作业"),
                    "type": .string("homework"),
                    "due_at": .string("2026-12-20T23:59:00"),
                    "due_date_hint": .string("2026-12-20")
                ])
            ])
        ]
        XCTAssertThrowsError(try AgentTaskOps.dryRun(operations: badDueOp, on: initial, now: now))

        // Valid dry-run does NOT mutate initial or SQLite
        let validOps: [JSONValue] = [
            .object([
                "op": .string("task.add"),
                "entry": .object([
                    "title": .string("第五章作业"),
                    "type": .string("homework"),
                    "course": .string("高等数学"),
                    "due_at": .string("2026-12-20T23:59:00")
                ])
            ]),
            .object([
                "op": .string("task.update"),
                "id": .string(existing.id),
                "fields": .object(["status": .string("done")])
            ])
        ]
        let dry = try AgentTaskOps.dryRun(operations: validOps, on: initial, now: now)
        XCTAssertEqual(dry.items.count, 2)
        XCTAssertTrue(dry.syncOverwriteRisk)
        XCTAssertEqual(try store.load().tasks.count, 1) // dry-run did not touch SQLite

        // PendingPlanStore TTL + take
        let plans = PendingPlanStore(ttl: 600, maxCount: 2)
        let t0 = Date(timeIntervalSince1970: 1_700_000_000)
        let plan = PendingTaskPlan(id: "p1", createdAt: t0, summary: dry.summary, items: dry.items, operations: validOps, syncOverwriteRisk: dry.syncOverwriteRisk)
        plans.insert(plan, now: t0)
        XCTAssertNil(plans.take(id: "p1", now: t0.addingTimeInterval(601))) // expired

        plans.insert(plan, now: t0)
        let taken = try XCTUnwrap(plans.take(id: "p1", now: t0.addingTimeInterval(60)))
        XCTAssertNil(plans.take(id: "p1", now: t0.addingTimeInterval(61))) // single-use

        // Atomic failure rollback: 1st op valid, 2nd op references missing task -> nothing written to SQLite
        let failingPlan = PendingTaskPlan(
            id: "p-fail",
            createdAt: t0,
            summary: "fail",
            items: [],
            operations: [
                validOps[0],
                .object(["op": .string("task.delete"), "id": .string("missing-id")])
            ],
            syncOverwriteRisk: false
        )
        XCTAssertThrowsError(try AgentTaskOps.commit(plan: failingPlan, store: store, currentState: initial, now: now))
        XCTAssertEqual(try store.load().tasks.count, 1)

        // Successful commit writes both changes atomically
        let committed = try AgentTaskOps.commit(plan: taken, store: store, currentState: initial, now: now)
        XCTAssertEqual(committed.tasks.count, 2)
        XCTAssertEqual(committed.tasks[existing.id]?.status, "done")
        XCTAssertNotNil(committed.tasks[existing.id]?.confirmed_at)
        XCTAssertEqual(committed.pending.count, 1) // yiban status op enqueued
        XCTAssertEqual(try store.load().tasks.count, 2)

        // Manual task delete does NOT enqueue phantom manual pending op
        let manualTask = try XCTUnwrap(committed.tasks.values.first { $0.source == "manual" })
        let deleteManualPlan = PendingTaskPlan(
            id: "p-del",
            createdAt: t0,
            summary: "del",
            items: [],
            operations: [.object(["op": .string("task.delete"), "id": .string(manualTask.id)])],
            syncOverwriteRisk: false
        )
        let afterDelete = try AgentTaskOps.commit(plan: deleteManualPlan, store: store, currentState: committed, now: now)
        XCTAssertEqual(afterDelete.tasks.count, 1)
        XCTAssertEqual(afterDelete.pending.count, 1) // unchanged; no manual op enqueued
    }

    func testAgentConverseToolLoopAndNoWriteBeforeConfirm() async throws {
        let transport = MockAgentTransport()
        transport.responses = [
            (200, #"""
            {
              "choices": [{
                "message": {
                  "role": "assistant",
                  "content": null,
                  "tool_calls": [{
                    "id": "tc1",
                    "type": "function",
                    "function": {
                      "name": "propose_task_ops",
                      "arguments": "{\"operations\":[{\"op\":\"task.add\",\"entry\":{\"title\":\"微积分作业\",\"type\":\"homework\",\"due_at\":\"2026-12-20T23:59:00\"}}]}"
                    }
                  }]
                }
              }]
            }
            """#),
            (200, #"""
            {
              "choices": [{
                "message": {
                  "role": "assistant",
                  "content": "已生成新增「微积分作业」的预览，请点击确认应用。"
                }
              }]
            }
            """#)
        ]

        let client = AgentClient(transport: transport)
        let config = AgentConfig(baseURL: "https://api.deepseek.com/v1", model: "deepseek-chat", keySaved: true)
        let context = AgentToolContext(taskState: TaskState(), cachedOverview: nil)
        let result = try await client.converse(
            userMessage: "帮我加一个微积分作业",
            history: [],
            config: config,
            apiKey: "sk-test-secret",
            context: context
        )

        XCTAssertEqual(transport.capturedRequests.count, 2)
        XCTAssertEqual(result.reply, "已生成新增「微积分作业」的预览，请点击确认应用。")
        XCTAssertEqual(result.proposedPlan?.items.count, 1)
        XCTAssertEqual(result.proposedPlan?.items.first?.op, "task.add")
        XCTAssertTrue(context.taskState.tasks.isEmpty) // strictly dry-run until user confirms
    }
}
