import Foundation
import XCTest
@testable import StudyInbox

private final class TestAgentSecrets: AgentSecretStore {
    var key: String?
    func readKey() -> String? { key }
    func saveKey(_ key: String) -> Bool { self.key = key; return true }
    func deleteKey() { key = nil }
}

private final class ScriptedAgent: AgentLLMTransport {
    var requests: [URLRequest] = []
    var replies: [String]

    init(_ replies: [String]) { self.replies = replies }

    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        requests.append(request)
        guard !replies.isEmpty else { throw AgentError.timeout }
        let url = try XCTUnwrap(request.url)
        let http = try XCTUnwrap(HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil))
        return (Data(replies.removeFirst().utf8), http)
    }
}

final class AuditAgentTests: XCTestCase {
    private let endpoint = "https://model.example.invalid/v1"
    private let key = "synthetic-api-key"
    private let token = "synthetic-pc-token"

    func testChangingAgentOriginRequiresExplicitKey() throws {
        let name = "audit.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: name))
        defer { defaults.removePersistentDomain(forName: name) }
        let store = AgentConfigStore(defaults: defaults, secretStore: TestAgentSecrets())
        _ = try store.save(baseURL: endpoint, model: "chat", inputKey: key)
        for url in ["https://other.example.invalid", "http://model.example.invalid", "https://model.example.invalid:9000"] {
            XCTAssertThrowsError(try store.save(baseURL: url, model: "chat", inputKey: " ")) {
                XCTAssertEqual($0 as? AgentConfigError, .changedService)
            }
            XCTAssertEqual(store.loadPublic().baseURL, endpoint)
        }
        _ = try store.save(baseURL: endpoint + "/chat/completions", model: "chat2", inputKey: "")
        XCTAssertEqual(store.readAPIKey(), key)
        XCTAssertFalse(AgentConfigValidator.shouldUseLowReasoningEffort(baseURL: endpoint + "/api.deepseek.com", model: "chat"))
    }

    @MainActor
    func testConversationRedactsBothSecretsOnDiskAndInToolLoop() async throws {
        let name = "audit.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: name))
        defer { defaults.removePersistentDomain(forName: name) }
        defaults.set(token, forKey: "pcToken")
        let config = AgentConfigStore(defaults: defaults, secretStore: TestAgentSecrets())
        _ = try config.save(baseURL: endpoint, model: "chat", inputKey: key)
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let cache = AgentSessionCache(url: directory.appendingPathComponent("chat.json"))
        cache.save((0..<40).map { AgentChatMessage(role: "user", content: "history \($0) \(key) \(token)") })
        let transport = ScriptedAgent([
            #"{"choices":[{"message":{"tool_calls":[{"id":"a","type":"function","function":{"name":"get_tasks","arguments":"{}"}}]}}]}"#,
            #"{"choices":[{"message":{"content":"synthetic-api-key synthetic-pc-token"}}]}"#
        ])
        let agent = AgentModel(configStore: config, sessionCache: cache, client: AgentClient(transport: transport))
        XCTAssertEqual(cache.load().first?.content, "history 0 [已隐藏] [已隐藏]")
        var state = TaskState()
        let task = StudyTask("manual", nil, "notice", "通知 \(token) \(key)")
        state.tasks[task.id] = task
        await agent.send("\(key) \(token)", context: AgentToolContext(taskState: state, cachedOverview: nil))
        XCTAssertNil(agent.errorMessage)
        XCTAssertEqual(transport.requests.count, 2)
        for request in transport.requests {
            XCTAssertEqual(request.value(forHTTPHeaderField: "Authorization"), "Bearer " + key)
            let body = String(decoding: try XCTUnwrap(request.httpBody), as: UTF8.self)
            XCTAssertFalse(body.contains(key))
            XCTAssertFalse(body.contains(token))
            XCTAssertFalse(body.contains("history 0 "))
        }
        XCTAssertEqual(agent.messages.suffix(2).map(\.content), ["[已隐藏] [已隐藏]", "[已隐藏] [已隐藏]"])
        XCTAssertEqual(cache.load(), agent.messages)
        agent.clearConversation()
        XCTAssertTrue(cache.load().isEmpty)
        XCTAssertTrue(agent.messages.isEmpty)
    }

    func testUnknownToolCannotWriteScheduleAndStopsAtLimit() async throws {
        let reply = #"{"choices":[{"message":{"tool_calls":[{"id":"a","type":"function","function":{"name":"propose_schedule_ops","arguments":"{}"}}]}}]}"#
        let transport = ScriptedAgent(Array(repeating: reply, count: AgentClient.maxRounds + 1))
        let client = AgentClient(transport: transport)
        let config = AgentConfig(baseURL: endpoint, model: "chat", keySaved: true)
        let result = try await client.converse(userMessage: "查询日程", history: [], config: config, apiKey: key,
            context: AgentToolContext(taskState: TaskState(), cachedOverview: nil))
        XCTAssertNil(result.proposedPlan)
        XCTAssertTrue(result.reply.contains("上限"))
        XCTAssertEqual(transport.requests.count, AgentClient.maxRounds + 1)
        let body = try XCTUnwrap(transport.requests.last?.httpBody)
        let json = try JSONDecoder().decode(JSONValue.self, from: body)
        XCTAssertEqual(json["tool_choice"], .string("none"))
        XCTAssertTrue(String(decoding: body, as: UTF8.self).contains("该工具不在允许列表中"))
    }

    func testChangedTargetInvalidatesConfirmedPlanWithoutSQLiteWrite() async throws {
        let transport = ScriptedAgent([
            #"{"choices":[{"message":{"tool_calls":[{"id":"p","type":"function","function":{"name":"propose_task_ops","arguments":"{\"operations\":[{\"op\":\"task.delete\",\"id\":\"yiban:1\"}]}"}}]}}]}"#,
            #"{"choices":[{"message":{"content":"等待确认"}}]}"#
        ])
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let store = try TaskStore(url: directory.appendingPathComponent("tasks.db"))
        let task = StudyTask("yiban", "1", "homework", "原作业")
        var state = TaskState()
        state.tasks[task.id] = task
        let result = try await AgentClient(transport: transport).converse(userMessage: "删除原作业", history: [],
            config: AgentConfig(baseURL: endpoint, model: "chat", keySaved: true), apiKey: key,
            context: AgentToolContext(taskState: state, cachedOverview: nil))
        let plan = try XCTUnwrap(result.proposedPlan)
        let pending = PendingPlanStore()
        pending.insert(plan)
        let taken = try XCTUnwrap(pending.take(id: plan.id))
        state.tasks[task.id]?.title = "同步后的作业"
        try store.save(state)
        XCTAssertThrowsError(try AgentTaskOps.commit(plan: taken, store: store, currentState: state)) {
            XCTAssertEqual(($0 as? AgentOpError)?.code, "conflict")
        }
        let loaded = try store.load()
        XCTAssertEqual(loaded.tasks[task.id]?.title, "同步后的作业")
        XCTAssertTrue(loaded.deleted.isEmpty && loaded.pending.isEmpty)
    }

    func testAgentCannotInvalidatePlatformSnapshotIdentity() throws {
        let hashed = StudyTask("yiban", nil, "homework", "原作业")
        let course = StudyTask("yuketang", "course:1", "course", "数学")
        var state = TaskState()
        state.tasks = [hashed.id: hashed, course.id: course]
        func update(_ id: String, _ fields: [String: JSONValue]) throws -> AgentDryRunResult {
            let op = JSONValue.object(["op": .string("task.update"), "id": .string(id), "fields": .object(fields)])
            return try AgentTaskOps.dryRun(operations: [op], on: state)
        }
        XCTAssertThrowsError(try update(hashed.id, ["title": .string("改名")]))
        XCTAssertThrowsError(try update(course.id, ["type": .string("homework")]))
        XCTAssertNoThrow(try update(hashed.id, ["status": .string("done")]))
    }
}
