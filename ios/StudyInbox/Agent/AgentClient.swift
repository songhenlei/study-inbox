import Foundation

struct AgentChatMessage: Codable, Identifiable, Equatable {
    let id: String
    let role: String // "user" or "assistant"
    let content: String
    let createdAt: String

    init(id: String = UUID().uuidString, role: String, content: String, createdAt: String = TaskRules.clock()) {
        self.id = id
        self.role = role
        self.content = content
        self.createdAt = createdAt
    }

    func redacted(secrets: [String]) -> AgentChatMessage {
        AgentChatMessage(id: id, role: role, content: AgentConfigValidator.redact(content, secrets: secrets), createdAt: createdAt)
    }
}

enum AgentError: LocalizedError, Equatable {
    case notConfigured
    case invalidEndpoint
    case unauthorized
    case rateLimited
    case serverUnavailable
    case requestRejected(Int)
    case timeout
    case network
    case invalidResponse

    var errorDescription: String? {
        switch self {
        case .notConfigured:
            return "请先在右上角设置 Agent 模型"
        case .invalidEndpoint:
            return "模型地址无效，请检查 Base URL"
        case .unauthorized:
            return "模型服务拒绝鉴权，请检查 API Key 和访问权限"
        case .rateLimited:
            return "模型服务限流或额度不足，请稍后重试"
        case .serverUnavailable:
            return "模型服务暂时不可用，请稍后重试"
        case let .requestRejected(status):
            return "模型服务拒绝请求（HTTP \(status)），请检查 Base URL 和模型名称"
        case .timeout:
            return "模型请求超时，请稍后重试"
        case .network:
            return "无法连接模型服务，请检查网络和 Base URL"
        case .invalidResponse:
            return "模型返回了无效的响应格式"
        }
    }
}

struct ParsedToolCall: Equatable {
    let id: String
    let name: String
    let arguments: String
}

struct ParsedLLMMessage: Equatable {
    let content: String?
    let toolCalls: [ParsedToolCall]
}

struct AgentToolContext {
    let taskState: TaskState
    let cachedOverview: CachedOverview?
}

struct AgentTurnResult {
    let reply: String
    let proposedPlan: PendingTaskPlan?
}

protocol AgentLLMTransport {
    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse)
}

final class URLSessionAgentTransport: AgentLLMTransport {
    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 60
        config.timeoutIntervalForResource = 60
        let session = URLSession(configuration: config, delegate: AgentNoRedirect(), delegateQueue: nil)
        defer { session.finishTasksAndInvalidate() }
        do {
            let (data, response) = try await session.data(for: request)
            guard let http = response as? HTTPURLResponse else {
                throw AgentError.invalidResponse
            }
            return (data, http)
        } catch let error as AgentError {
            throw error
        } catch let error as URLError where error.code == .timedOut {
            throw AgentError.timeout
        } catch {
            throw AgentError.network
        }
    }
}

private final class AgentNoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest,
        completionHandler: @escaping (URLRequest?) -> Void
    ) {
        completionHandler(nil)
    }
}

final class AgentClient {
    static let maxRounds = 6
    private let transport: AgentLLMTransport

    init(transport: AgentLLMTransport = URLSessionAgentTransport()) {
        self.transport = transport
    }

    static func systemPrompt(today: String) -> String {
        """
        你是学习助手。当前北京时间日期为 \(today)。\
        只使用提供的工具读取任务与日程表，缺少数据时直接说明，不编造。\
        只有本地任务可以提出修改（作业/考试/通知等）。日程表仅供查询，如需修改请引导用户在「日程表」中操作。\
        修改本地任务前必须先调用 propose_task_ops 生成预览，并告知用户点击「确认应用」后才会写入；你不能自行确认。\
        回复保持简短：只说明做了什么或等待用户确认什么，默认 1–3 句，不要输出长表格或复述全部数据；用户要求添加或修改任务时直接调用工具生成预览。
        """
    }

    static func toolDefinitions() -> [JSONValue] {
        let emptyParams: JSONValue = .object([
            "type": .string("object"),
            "properties": .object([:]),
            "additionalProperties": .bool(false)
        ])

        let getTasksParams: JSONValue = .object([
            "type": .string("object"),
            "properties": .object([
                "type": .object([
                    "type": .string("string"),
                    "description": .string("可选任务类型：homework、exam、notice 或 course")
                ]),
                "include_ignored": .object([
                    "type": .string("boolean"),
                    "description": .string("是否包含已忽略任务，默认 false")
                ])
            ]),
            "additionalProperties": .bool(false)
        ])

        let proposeParams: JSONValue = .object([
            "type": .string("object"),
            "properties": .object([
                "operations": .object([
                    "type": .string("array"),
                    "minItems": .int(1),
                    "maxItems": .int(500),
                    "items": .object([
                        "type": .string("object"),
                        "properties": .object([
                            "op": .object([
                                "type": .string("string"),
                                "enum": .array([
                                    .string("task.add"),
                                    .string("task.update"),
                                    .string("task.delete"),
                                    .string("task.ignore"),
                                    .string("task.unignore")
                                ])
                            ])
                        ]),
                        "required": .array([.string("op")])
                    ])
                ])
            ]),
            "required": .array([.string("operations")]),
            "additionalProperties": .bool(false)
        ])

        return [
            makeTool("get_state", "读取本地任务版本、任务数、忽略数及是否有日程表数据", emptyParams),
            makeTool("get_tasks", "读取手机本地任务列表（作业/考试/通知/课程）", getTasksParams),
            makeTool("get_schedule", "查询日程与考试（只读）", emptyParams),
            makeTool("get_timetable", "查询课程与学期作息（只读）", emptyParams),
            makeTool(
                "propose_task_ops",
                "预览本地任务变更（不立即写入，需用户确认）。task.add 用 entry（必填 title、type；可选 course/start_at/due_at/due_date_hint/status/url/url_kind）；task.update 用 id 和 fields；task.delete/task.ignore/task.unignore 用 id。时间为北京时间 YYYY-MM-DDTHH:MM:SS。",
                proposeParams
            )
        ]
    }

    private static func makeTool(_ name: String, _ description: String, _ parameters: JSONValue) -> JSONValue {
        .object([
            "type": .string("function"),
            "function": .object([
                "name": .string(name),
                "description": .string(description),
                "parameters": parameters
            ])
        ])
    }

    static func buildRequestBody(
        model: String,
        baseURL: String,
        messages: [JSONValue],
        tools: [JSONValue],
        allowTools: Bool
    ) -> [String: JSONValue] {
        var body: [String: JSONValue] = [
            "model": .string(model),
            "messages": .array(messages),
            "tools": .array(tools),
            "tool_choice": .string(allowTools ? "auto" : "none")
        ]
        if AgentConfigValidator.shouldUseLowReasoningEffort(baseURL: baseURL, model: model) {
            body["reasoning_effort"] = .string("low")
        }
        return body
    }

    static func mapHTTPStatus(_ status: Int) -> AgentError? {
        switch status {
        case 200..<300: return nil
        case 401, 403: return .unauthorized
        case 429: return .rateLimited
        case 500..<600: return .serverUnavailable
        default: return .requestRejected(status)
        }
    }

    static func parseCompletionMessage(from data: Data, secrets: [String]) throws -> ParsedLLMMessage {
        guard let root = try? JSONDecoder().decode(JSONValue.self, from: data),
              let choices = root["choices"]?.arrayValue,
              let firstChoice = choices.first,
              let message = firstChoice["message"]?.objectValue else {
            throw AgentError.invalidResponse
        }

        let content: String?
        if let rawContent = message["content"] {
            if rawContent.isNull {
                content = nil
            } else if let text = rawContent.stringValue {
                content = AgentConfigValidator.redact(text, secrets: secrets)
            } else {
                throw AgentError.invalidResponse
            }
        } else {
            content = nil
        }

        var parsedCalls: [ParsedToolCall] = []
        if let rawCalls = message["tool_calls"], !rawCalls.isNull {
            guard let items = rawCalls.arrayValue, items.count <= 16 else {
                throw AgentError.invalidResponse
            }
            var seenIDs = Set<String>()
            for item in items {
                guard let obj = item.objectValue,
                      let id = obj["id"]?.stringValue, !id.isEmpty, id.count <= 256,
                      obj["type"]?.stringValue == "function",
                      let fn = obj["function"]?.objectValue,
                      let name = fn["name"]?.stringValue, !name.isEmpty,
                      let args = fn["arguments"]?.stringValue,
                      seenIDs.insert(id).inserted else {
                    throw AgentError.invalidResponse
                }
                parsedCalls.append(ParsedToolCall(
                    id: AgentConfigValidator.redact(id, secrets: secrets),
                    name: AgentConfigValidator.redact(name, secrets: secrets),
                    arguments: args
                ))
            }
        }

        return ParsedLLMMessage(content: content, toolCalls: parsedCalls)
    }

    func converse(
        userMessage: String,
        history: [AgentChatMessage],
        config: AgentConfig,
        apiKey: String,
        context: AgentToolContext,
        redacting additionalSecrets: [String] = [],
        now: Date = Date()
    ) async throws -> AgentTurnResult {
        guard config.isConfigured, !apiKey.isEmpty else {
            throw AgentError.notConfigured
        }
        guard let endpoint = AgentConfigValidator.endpointURL(from: config.baseURL) else {
            throw AgentError.invalidEndpoint
        }

        let secrets = [apiKey] + additionalSecrets.filter { $0 != apiKey }
        let today = TermScheduleLogic.dateOnlyFormatter().string(from: now)
        let nowClock = TaskRules.clock(now)
        var messages: [JSONValue] = [
            .object([
                "role": .string("system"),
                "content": .string(Self.systemPrompt(today: today))
            ])
        ]
        for msg in history.suffix(30) where msg.role == "user" || msg.role == "assistant" {
            messages.append(.object([
                "role": .string(msg.role),
                "content": .string(AgentConfigValidator.redact(msg.content, secrets: secrets))
            ]))
        }
        messages.append(.object([
            "role": .string("user"),
            "content": .string(AgentConfigValidator.redact(userMessage, secrets: secrets))
        ]))

        let tools = Self.toolDefinitions()
        var proposedPlan: PendingTaskPlan? = nil

        for round in 0...Self.maxRounds {
            try Task.checkCancellation()
            let allowTools = round < Self.maxRounds
            let body = Self.buildRequestBody(
                model: config.model,
                baseURL: config.baseURL,
                messages: messages,
                tools: tools,
                allowTools: allowTools
            )
            var request = URLRequest(url: endpoint, timeoutInterval: 60)
            request.httpMethod = "POST"
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.setValue("Bearer \(apiKey)", forHTTPHeaderField: "Authorization")
            request.httpBody = try JSONEncoder().encode(JSONValue.object(body))

            let (data, http) = try await transport.send(request)
            try Task.checkCancellation()
            if let httpErr = Self.mapHTTPStatus(http.statusCode) {
                throw httpErr
            }

            let parsed = try Self.parseCompletionMessage(from: data, secrets: secrets)
            if parsed.toolCalls.isEmpty {
                let text = parsed.content?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                if !text.isEmpty {
                    return AgentTurnResult(reply: text, proposedPlan: proposedPlan)
                }
                if proposedPlan != nil {
                    return AgentTurnResult(reply: "已生成本地任务变更预览，请确认后应用。", proposedPlan: proposedPlan)
                }
                throw AgentError.invalidResponse
            }

            if round == Self.maxRounds {
                let fallback = proposedPlan != nil
                    ? "已达到工具调用上限。请检查下方预览，确认后才会应用。"
                    : "已达到工具调用上限。请缩小问题范围后重试。"
                return AgentTurnResult(reply: fallback, proposedPlan: proposedPlan)
            }

            var normalizedCalls: [JSONValue] = []
            var toolMessages: [JSONValue] = []
            for call in parsed.toolCalls {
                if call.name == "propose_task_ops" { proposedPlan = nil }
                let decodedArgs = try? JSONDecoder().decode(JSONValue.self, from: Data(call.arguments.utf8))
                let toolResult: JSONValue
                let safeArgsString: String
                if let argObj = decodedArgs?.objectValue,
                   decodedArgs?.redacted(secrets: secrets) == decodedArgs {
                    safeArgsString = JSONValue.object(argObj).jsonString()
                    toolResult = executeTool(
                        name: call.name,
                        args: argObj,
                        context: context,
                        now: now,
                        nowClock: nowClock,
                        secrets: secrets,
                        proposedPlan: &proposedPlan
                    )
                } else {
                    safeArgsString = "{}"
                    toolResult = .object([
                        "ok": .bool(false),
                        "error": .string("工具参数须为有效 JSON 对象且不得包含凭据")
                    ])
                }

                normalizedCalls.append(.object([
                    "id": .string(call.id),
                    "type": .string("function"),
                    "function": .object([
                        "name": .string(call.name),
                        "arguments": .string(safeArgsString)
                    ])
                ]))
                toolMessages.append(.object([
                    "role": .string("tool"),
                    "tool_call_id": .string(call.id),
                    "content": .string(toolResult.redacted(secrets: secrets).jsonString())
                ]))
            }

            messages.append(.object([
                "role": .string("assistant"),
                "content": parsed.content.map { JSONValue.string($0) } ?? JSONValue.null,
                "tool_calls": .array(normalizedCalls)
            ]))
            messages.append(contentsOf: toolMessages)
        }

        return AgentTurnResult(reply: "处理完成。", proposedPlan: proposedPlan)
    }

    // MARK: - Local Tool Execution (Read-Only + Dry-Run Only)

    private func executeTool(
        name: String,
        args: [String: JSONValue],
        context: AgentToolContext,
        now: Date,
        nowClock: String,
        secrets: [String],
        proposedPlan: inout PendingTaskPlan?
    ) -> JSONValue {
        switch name {
        case "get_state":
            let revision = Int(context.taskState.meta["revision"] ?? "") ?? 0
            return .object([
                "ok": .bool(true),
                "revision": .int(revision),
                "task_count": .int(context.taskState.tasks.count),
                "ignored_count": .int(context.taskState.ignored.count),
                "pending_ops_count": .int(context.taskState.pending.count),
                "has_overview_cache": .bool(context.cachedOverview != nil),
                "overview_cached_at": context.cachedOverview.map { JSONValue.string($0.cachedAt) } ?? JSONValue.null
            ])

        case "get_tasks":
            let filterType = args["type"]?.stringValue?.trimmingCharacters(in: .whitespacesAndNewlines)
            let includeIgnored = args["include_ignored"]?.boolValue ?? false
            let rows = context.taskState.tasks.values
                .filter { task in
                    let isIgnored = context.taskState.ignored[task.id] != nil
                    if !includeIgnored && isIgnored { return false }
                    if let filterType, !filterType.isEmpty, task.type != filterType { return false }
                    return true
                }
                .sorted { ($0.due_at ?? "~", $0.title, $0.id) < ($1.due_at ?? "~", $1.title, $1.id) }
                .prefix(200)
                .map { task -> JSONValue in
                    .object([
                        "id": .string(task.id),
                        "source": .string(task.source),
                        "type": .string(task.type),
                        "title": .string(task.title),
                        "course": task.course.map { JSONValue.string($0) } ?? JSONValue.null,
                        "start_at": task.start_at.map { JSONValue.string($0) } ?? JSONValue.null,
                        "due_at": task.due_at.map { JSONValue.string($0) } ?? JSONValue.null,
                        "due_date_hint": task.due_date_hint.map { JSONValue.string($0) } ?? JSONValue.null,
                        "status": .string(task.status),
                        "ignored": .bool(context.taskState.ignored[task.id] != nil)
                    ])
                }
            return .object([
                "ok": .bool(true),
                "count": .int(rows.count),
                "tasks": .array(Array(rows))
            ])

        case "get_schedule":
            guard let cached = context.cachedOverview else {
                return .object([
                    "ok": .bool(true),
                    "cached": .bool(false),
                    "message": .string("请先连接电脑刷新日程表")
                ])
            }
            let events = cached.overview.schedule.prefix(150).map { ev -> JSONValue in
                .object([
                    "id": .int(ev.id),
                    "title": .string(ev.title),
                    "start_at": .string(ev.start_at),
                    "end_at": .string(ev.end_at),
                    "location": ev.location.map { JSONValue.string($0) } ?? JSONValue.null,
                    "note": ev.note.map { JSONValue.string($0) } ?? JSONValue.null
                ])
            }
            let exams = cached.overview.exams.prefix(100).map { ex -> JSONValue in
                .object([
                    "id": .string(ex.id),
                    "title": .string(ex.title),
                    "course": ex.course.map { JSONValue.string($0) } ?? JSONValue.null,
                    "start_at": ex.start_at.map { JSONValue.string($0) } ?? JSONValue.null,
                    "due_at": ex.due_at.map { JSONValue.string($0) } ?? JSONValue.null
                ])
            }
            return .object([
                "ok": .bool(true),
                "cached": .bool(true),
                "cached_at": .string(cached.cachedAt),
                "read_only": .bool(true),
                "schedule": .array(Array(events)),
                "exams": .array(Array(exams))
            ])

        case "get_timetable":
            guard let cached = context.cachedOverview else {
                return .object([
                    "ok": .bool(true),
                    "cached": .bool(false),
                    "message": .string("请先连接电脑刷新日程表")
                ])
            }
            let rows = cached.overview.timetable.prefix(200).map { row -> JSONValue in
                .object([
                    "day": .int(row.day),
                    "start": .int(row.start),
                    "end": .int(row.end),
                    "name": .string(row.name),
                    "weeks": .string(row.weeks),
                    "room": row.room.map { JSONValue.string($0) } ?? JSONValue.null,
                    "teacher": row.teacher.map { JSONValue.string($0) } ?? JSONValue.null,
                    "note": row.note.map { JSONValue.string($0) } ?? JSONValue.null
                ])
            }
            return .object([
                "ok": .bool(true),
                "cached": .bool(true),
                "cached_at": .string(cached.cachedAt),
                "read_only": .bool(true),
                "term_start": (cached.overview.term?.start ?? cached.overview.term?.calendar?.start).map { JSONValue.string($0) } ?? JSONValue.null,
                "timetable": .array(Array(rows))
            ])

        case "propose_task_ops":
            guard let ops = args["operations"]?.arrayValue else {
                return .object([
                    "ok": .bool(false),
                    "error": .string("propose_task_ops 必须提供 operations 数组")
                ])
            }
            do {
                let dry = try AgentTaskOps.dryRun(operations: ops, on: context.taskState, now: nowClock)
                guard dry.items.allSatisfy({ item in
                    AgentConfigValidator.redact(item.label, secrets: secrets) == item.label &&
                    AgentConfigValidator.redact(item.detail, secrets: secrets) == item.detail
                }) else {
                    return .object(["ok": .bool(false), "error": .string("预览含有凭据，已取消")])
                }
                let plan = PendingTaskPlan(
                    id: UUID().uuidString,
                    createdAt: now,
                    summary: dry.summary,
                    items: dry.items,
                    operations: ops,
                    syncOverwriteRisk: dry.syncOverwriteRisk,
                    targets: AgentTaskOps.targets(for: ops, in: context.taskState)
                )
                proposedPlan = plan
                return .object([
                    "ok": .bool(true),
                    "dry_run": .bool(true),
                    "requires_user_confirmation": .bool(true),
                    "plan_id": .string(plan.id),
                    "summary": .string(plan.summary),
                    "items": .array(plan.items.map { item in
                        .object([
                            "op": .string(item.op),
                            "label": .string(item.label),
                            "detail": .string(item.detail),
                            "sync_overwrite_risk": .bool(item.syncOverwriteRisk)
                        ])
                    })
                ])
            } catch let error as AgentOpError {
                return .object([
                    "ok": .bool(false),
                    "code": .string(error.code),
                    "error": .string(error.localizedDescription)
                ])
            } catch {
                return .object([
                    "ok": .bool(false),
                    "error": .string(error.localizedDescription)
                ])
            }

        default:
            return .object([
                "ok": .bool(false),
                "error": .string("该工具不在允许列表中")
            ])
        }
    }
}
