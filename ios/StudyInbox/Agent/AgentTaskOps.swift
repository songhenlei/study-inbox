import Foundation

enum JSONValue: Codable, Equatable {
    case null
    case bool(Bool)
    case int(Int)
    case double(Double)
    case string(String)
    case array([JSONValue])
    case object([String: JSONValue])

    init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        if container.decodeNil() {
            self = .null
        } else if let b = try? container.decode(Bool.self) {
            self = .bool(b)
        } else if let i = try? container.decode(Int.self) {
            self = .int(i)
        } else if let d = try? container.decode(Double.self) {
            self = .double(d)
        } else if let s = try? container.decode(String.self) {
            self = .string(s)
        } else if let arr = try? container.decode([JSONValue].self) {
            self = .array(arr)
        } else if let obj = try? container.decode([String: JSONValue].self) {
            self = .object(obj)
        } else {
            throw DecodingError.dataCorruptedError(in: container, debugDescription: "Unsupported JSON value")
        }
    }

    func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        switch self {
        case .null:
            try container.encodeNil()
        case let .bool(b):
            try container.encode(b)
        case let .int(i):
            try container.encode(i)
        case let .double(d):
            try container.encode(d)
        case let .string(s):
            try container.encode(s)
        case let .array(arr):
            try container.encode(arr)
        case let .object(obj):
            try container.encode(obj)
        }
    }

    var stringValue: String? {
        if case let .string(s) = self { return s }
        return nil
    }

    var boolValue: Bool? {
        if case let .bool(b) = self { return b }
        return nil
    }

    var intValue: Int? {
        if case let .int(i) = self { return i }
        return nil
    }

    var arrayValue: [JSONValue]? {
        if case let .array(a) = self { return a }
        return nil
    }

    var objectValue: [String: JSONValue]? {
        if case let .object(o) = self { return o }
        return nil
    }

    var isNull: Bool {
        if case .null = self { return true }
        return false
    }

    subscript(_ key: String) -> JSONValue? {
        objectValue?[key]
    }

    func redacted(secrets: [String]) -> JSONValue {
        switch self {
        case let .string(s):
            return .string(AgentConfigValidator.redact(s, secrets: secrets))
        case let .array(arr):
            return .array(arr.map { $0.redacted(secrets: secrets) })
        case let .object(obj):
            var next: [String: JSONValue] = [:]
            for (k, v) in obj {
                next[AgentConfigValidator.redact(k, secrets: secrets)] = v.redacted(secrets: secrets)
            }
            return .object(next)
        default:
            return self
        }
    }

    func jsonString() -> String {
        guard let data = try? JSONEncoder().encode(self),
              let text = String(data: data, encoding: .utf8) else {
            return "{}"
        }
        return text
    }
}

struct AgentOpError: LocalizedError, Equatable {
    let code: String
    let message: String
    let index: Int?

    var errorDescription: String? {
        if let index {
            return "第 \(index + 1) 条操作失败：\(message)"
        }
        return message
    }
}

struct AgentPreviewItem: Codable, Identifiable, Equatable {
    let id: String
    let op: String
    let label: String
    let detail: String
    let syncOverwriteRisk: Bool
}

struct AgentPlanTarget: Equatable {
    let task: StudyTask?
    let ignored: Bool
    let deleted: Bool
}

struct PendingTaskPlan: Identifiable, Equatable {
    let id: String
    let createdAt: Date
    let summary: String
    let items: [AgentPreviewItem]
    let operations: [JSONValue]
    let syncOverwriteRisk: Bool
    var targets: [String: AgentPlanTarget] = [:]
}

struct AgentDryRunResult {
    let nextState: TaskState
    let summary: String
    let items: [AgentPreviewItem]
    let syncOverwriteRisk: Bool
}

enum AgentTaskOps {
    static let allowedOps: Set<String> = [
        "task.add", "task.update", "task.delete", "task.ignore", "task.unignore"
    ]
    static let writableFields: Set<String> = [
        "title", "type", "course", "start_at", "due_at", "due_date_hint", "status", "url", "url_kind"
    ]
    static let allowedTypes: Set<String> = ["homework", "exam", "course", "notice"]
    static let allowedStatuses: Set<String> = ["todo", "done", "unknown"]
    static let allowedURLKinds: Set<String> = ["detail", "course", "notice", "none"]

    static func dryRun(
        operations: [JSONValue],
        on state: TaskState,
        now: String = TaskRules.clock()
    ) throws -> AgentDryRunResult {
        guard (1...500).contains(operations.count) else {
            throw AgentOpError(code: "invalid_request", message: "每个方案须包含 1 至 500 条操作", index: nil)
        }
        var simulated = state
        var previewItems: [AgentPreviewItem] = []

        for (index, rawOp) in operations.enumerated() {
            guard let obj = rawOp.objectValue, let opName = obj["op"]?.stringValue else {
                throw AgentOpError(code: "invalid_request", message: "操作必须是包含 op 字段的对象", index: index)
            }
            guard allowedOps.contains(opName) else {
                throw AgentOpError(code: "unknown_op", message: "不支持的操作：\(opName)", index: index)
            }

            switch opName {
            case "task.add":
                let item = try applyAdd(obj, index: index, state: &simulated, now: now)
                previewItems.append(item)

            case "task.update":
                let item = try applyUpdate(obj, index: index, state: &simulated, now: now)
                previewItems.append(item)

            case "task.delete":
                let item = try applyDelete(obj, index: index, state: &simulated)
                previewItems.append(item)

            case "task.ignore":
                let item = try applyIgnore(obj, index: index, state: &simulated)
                previewItems.append(item)

            case "task.unignore":
                let item = try applyUnignore(obj, index: index, state: &simulated)
                previewItems.append(item)

            default:
                throw AgentOpError(code: "unknown_op", message: "不支持的操作：\(opName)", index: index)
            }
        }

        let summary = "预览 \(previewItems.count) 条本地任务操作，确认后才会写入"
        return AgentDryRunResult(
            nextState: simulated,
            summary: summary,
            items: previewItems,
            syncOverwriteRisk: previewItems.contains(where: \.syncOverwriteRisk)
        )
    }

    static func targets(for operations: [JSONValue], in state: TaskState) -> [String: AgentPlanTarget] {
        var targets: [String: AgentPlanTarget] = [:]
        for operation in operations {
            guard let id = operation["id"]?.stringValue?.trimmingCharacters(in: .whitespacesAndNewlines) else { continue }
            var task = state.tasks[id]
            // A refresh of identical content can change just these timestamps.
            task?.last_synced_at = nil
            task?.updated_at = nil
            targets[id] = AgentPlanTarget(task: task, ignored: state.ignored[id] != nil, deleted: state.deleted[id] != nil)
        }
        return targets
    }

    static func commit(
        plan: PendingTaskPlan,
        store: TaskStore,
        currentState: TaskState,
        now: String = TaskRules.clock()
    ) throws -> TaskState {
        guard plan.targets.isEmpty || plan.targets == targets(for: plan.operations, in: currentState) else {
            throw AgentOpError(code: "conflict", message: "任务在预览后已变更，请重新生成预览", index: nil)
        }
        let result = try dryRun(operations: plan.operations, on: currentState, now: now)
        try store.save(result.nextState)
        return result.nextState
    }

    // MARK: - Individual Operations

    private static func applyAdd(
        _ op: [String: JSONValue],
        index: Int,
        state: inout TaskState,
        now: String
    ) throws -> AgentPreviewItem {
        guard let entry = op["entry"]?.objectValue else {
            throw AgentOpError(code: "validation_error", message: "task.add 必须提供 entry 对象", index: index)
        }
        try rejectUnknownFields(entry, index: index)

        let title = try requiredText(entry["title"], label: "标题", maxLen: 200, index: index)
        let type = try requiredEnum(entry["type"], label: "类型", allowed: allowedTypes, index: index)
        let course = try optionalText(entry["course"], label: "课程", maxLen: 200, index: index)
        let startAt = try optionalDateTime(entry["start_at"], label: "开始时间", index: index)
        let dueAt = try optionalDateTime(entry["due_at"], label: "截止时间", index: index)
        let dueHint = try optionalDateHint(entry["due_date_hint"], index: index)
        if dueAt != nil && dueHint != nil {
            throw AgentOpError(code: "validation_error", message: "due_at 与 due_date_hint 不能同时填写", index: index)
        }

        let status: String
        if let rawStatus = entry["status"], !rawStatus.isNull {
            status = try requiredEnum(rawStatus, label: "状态", allowed: allowedStatuses, index: index)
        } else {
            status = "todo"
        }

        let url = try optionalHTTPURL(entry["url"], index: index)
        let urlKind: String
        if let rawKind = entry["url_kind"], !rawKind.isNull {
            urlKind = try requiredEnum(rawKind, label: "链接类型", allowed: allowedURLKinds, index: index)
        } else {
            urlKind = url == nil ? "none" : "detail"
        }

        let id = TaskIdentity.make("manual", nil, title, course, type)
        if state.deleted[id] != nil {
            throw AgentOpError(code: "permanently_deleted", message: "目标任务已在永久屏蔽列表中", index: index)
        }
        if state.tasks[id] != nil {
            throw AgentOpError(code: "already_exists", message: "已存在相同的本地任务：\(title)", index: index)
        }

        var task = StudyTask("manual", nil, type, title, course: course, status: status, url: url, kind: urlKind, now: now)
        task.start_at = startAt
        task.due_at = dueAt
        task.due_date_hint = dueHint
        task.confirmed_at = status == "done" ? now : nil
        state.tasks[task.id] = task

        let detailParts = [statusLabel(status), course, startAt.map { "开始 " + $0 },
                           (dueAt ?? dueHint).map { "截止 " + $0 }, url].compactMap { $0 }
        return AgentPreviewItem(
            id: "\(index)-add-\(task.id)",
            op: "task.add",
            label: "新增\(typeLabel(type))：\(title)",
            detail: detailParts.joined(separator: " · "),
            syncOverwriteRisk: false
        )
    }

    private static func applyUpdate(
        _ op: [String: JSONValue],
        index: Int,
        state: inout TaskState,
        now: String
    ) throws -> AgentPreviewItem {
        let id = try requiredText(op["id"], label: "任务 ID", maxLen: 256, index: index)
        guard let fields = op["fields"]?.objectValue, !fields.isEmpty else {
            throw AgentOpError(code: "empty_fields", message: "task.update 必须提供非空的 fields", index: index)
        }
        try rejectUnknownFields(fields, index: index)
        guard var current = state.tasks[id] else {
            throw AgentOpError(code: "not_found", message: "未找到任务 ID：\(id)", index: index)
        }

        let hasDueAtKey = fields.keys.contains("due_at")
        let hasDueHintKey = fields.keys.contains("due_date_hint")
        let nextDueAt = hasDueAtKey ? try optionalDateTime(fields["due_at"], label: "截止时间", index: index) : current.due_at
        let nextDueHint = hasDueHintKey ? try optionalDateHint(fields["due_date_hint"], index: index) : current.due_date_hint
        if hasDueAtKey && hasDueHintKey && nextDueAt != nil && nextDueHint != nil {
            throw AgentOpError(code: "validation_error", message: "due_at 与 due_date_hint 不能同时非空", index: index)
        }

        var changedDescriptions: [String] = []
        let oldStatus = current.status
        let oldTitle = current.title
        let wasShared = current.shared

        if fields.keys.contains("title") {
            current.title = try requiredText(fields["title"], label: "标题", maxLen: 200, index: index)
            changedDescriptions.append("标题→\(current.title)")
        }
        if fields.keys.contains("type") {
            current.type = try requiredEnum(fields["type"], label: "类型", allowed: allowedTypes, index: index)
            changedDescriptions.append("类型→\(typeLabel(current.type))")
        }
        if fields.keys.contains("course") {
            current.course = try optionalText(fields["course"], label: "课程", maxLen: 200, index: index)
            changedDescriptions.append("课程→\(current.course ?? "无")")
        }
        if fields.keys.contains("start_at") {
            current.start_at = try optionalDateTime(fields["start_at"], label: "开始时间", index: index)
            changedDescriptions.append("开始→\(current.start_at ?? "无")")
        }
        if hasDueAtKey {
            current.due_at = nextDueAt
            if nextDueAt != nil { current.due_date_hint = nil }
            changedDescriptions.append("截止→\(nextDueAt ?? "无")")
        }
        if hasDueHintKey {
            current.due_date_hint = nextDueHint
            if nextDueHint != nil { current.due_at = nil }
            changedDescriptions.append("日期提示→\(nextDueHint ?? "无")")
        }
        if fields.keys.contains("status") {
            let newStatus = try requiredEnum(fields["status"], label: "状态", allowed: allowedStatuses, index: index)
            current.status = newStatus
            current.confirmed_at = newStatus == "done" ? (current.confirmed_at ?? now) : nil
            changedDescriptions.append("状态→\(statusLabel(newStatus))")
        }
        if fields.keys.contains("url") {
            current.url = try optionalHTTPURL(fields["url"], index: index)
            changedDescriptions.append("链接→\(current.url ?? "无")")
        }
        if fields.keys.contains("url_kind") {
            current.url_kind = try requiredEnum(fields["url_kind"], label: "链接类型", allowed: allowedURLKinds, index: index)
            changedDescriptions.append("链接类型→\(current.url_kind ?? "none")")
        }

        // The PC validates every ID against source/native_id or the title/course/type hash.
        if Platform(rawValue: current.source) != nil {
            guard current.shared == wasShared else {
                throw AgentOpError(code: "validation_error", message: "平台网课和可同步任务不能相互转换", index: index)
            }
            if current.shared && TaskIdentity.make(current.source, current.native_id, current.title, current.course, current.type) != id {
                throw AgentOpError(code: "validation_error", message: "修改后任务编号与平台数据不符，无法同步", index: index)
            }
        }

        current.updated_at = now
        state.tasks[id] = current

        if Platform(rawValue: current.source) != nil && current.shared && current.status != oldStatus {
            state.pending.append((
                UUID().uuidString,
                StoredOp(platform: current.source, wire: DeviceOp(op: "status", id: current.id, status: current.status))
            ))
        }

        let risk = current.source != "manual"
        return AgentPreviewItem(
            id: "\(index)-update-\(id)",
            op: "task.update",
            label: "更新任务：\(oldTitle)",
            detail: changedDescriptions.joined(separator: "，") + (risk ? "（非手动任务，下次平台同步可能覆盖部分字段）" : ""),
            syncOverwriteRisk: risk
        )
    }

    private static func applyDelete(
        _ op: [String: JSONValue],
        index: Int,
        state: inout TaskState
    ) throws -> AgentPreviewItem {
        let id = try requiredText(op["id"], label: "任务 ID", maxLen: 256, index: index)
        guard let target = state.tasks[id] else {
            throw AgentOpError(code: "not_found", message: "未找到任务 ID：\(id)", index: index)
        }
        let enqueue = Platform(rawValue: target.source) != nil
        state.edit(target, operation: DeviceOp(op: "delete", id: id, status: nil), enqueue: enqueue)
        return AgentPreviewItem(
            id: "\(index)-delete-\(id)",
            op: "task.delete",
            label: "永久删除：\(target.title)",
            detail: "删除并永久屏蔽（ID: \(id)）",
            syncOverwriteRisk: enqueue && target.shared
        )
    }

    private static func applyIgnore(
        _ op: [String: JSONValue],
        index: Int,
        state: inout TaskState
    ) throws -> AgentPreviewItem {
        let id = try requiredText(op["id"], label: "任务 ID", maxLen: 256, index: index)
        if state.deleted[id] != nil {
            throw AgentOpError(code: "permanently_deleted", message: "目标任务已永久删除", index: index)
        }
        guard let target = state.tasks[id] else {
            throw AgentOpError(code: "not_found", message: "未找到任务 ID：\(id)", index: index)
        }
        let enqueue = Platform(rawValue: target.source) != nil
        state.edit(target, operation: DeviceOp(op: "ignore", id: id, status: nil), enqueue: enqueue)
        return AgentPreviewItem(
            id: "\(index)-ignore-\(id)",
            op: "task.ignore",
            label: "忽略任务：\(target.title)",
            detail: "移入「已忽略」",
            syncOverwriteRisk: enqueue && target.shared
        )
    }

    private static func applyUnignore(
        _ op: [String: JSONValue],
        index: Int,
        state: inout TaskState
    ) throws -> AgentPreviewItem {
        let id = try requiredText(op["id"], label: "任务 ID", maxLen: 256, index: index)
        guard let target = state.tasks[id] else {
            if let source = state.ignored[id] {
                let placeholder = StudyTask(source, nil, "homework", id)
                var synthetic = placeholder
                synthetic.id = id
                let enqueue = Platform(rawValue: source) != nil
                state.edit(synthetic, operation: DeviceOp(op: "unignore", id: id, status: nil), enqueue: enqueue)
                return AgentPreviewItem(
                    id: "\(index)-unignore-\(id)",
                    op: "task.unignore",
                    label: "恢复忽略：\(id)",
                    detail: "从「已忽略」移除",
                    syncOverwriteRisk: enqueue
                )
            }
            throw AgentOpError(code: "not_found", message: "未找到任务 ID：\(id)", index: index)
        }
        let enqueue = Platform(rawValue: target.source) != nil
        state.edit(target, operation: DeviceOp(op: "unignore", id: id, status: nil), enqueue: enqueue)
        return AgentPreviewItem(
            id: "\(index)-unignore-\(id)",
            op: "task.unignore",
            label: "恢复任务：\(target.title)",
            detail: "移回学习",
            syncOverwriteRisk: enqueue && target.shared
        )
    }

    // MARK: - Field Validators

    private static func rejectUnknownFields(_ dict: [String: JSONValue], index: Int) throws {
        let unknown = Set(dict.keys).subtracting(writableFields)
        if !unknown.isEmpty {
            let names = unknown.sorted().joined(separator: ", ")
            throw AgentOpError(code: "unknown_fields", message: "包含不可写或未知字段：\(names)", index: index)
        }
    }

    private static func requiredText(_ value: JSONValue?, label: String, maxLen: Int, index: Int) throws -> String {
        guard let raw = value?.stringValue else {
            throw AgentOpError(code: "validation_error", message: "\(label)必须是字符串", index: index)
        }
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed.count <= maxLen else {
            throw AgentOpError(code: "validation_error", message: "\(label)不能为空且不超过 \(maxLen) 字", index: index)
        }
        return trimmed
    }

    private static func optionalText(_ value: JSONValue?, label: String, maxLen: Int, index: Int) throws -> String? {
        guard let value, !value.isNull else { return nil }
        guard let raw = value.stringValue else {
            throw AgentOpError(code: "validation_error", message: "\(label)必须是字符串或 null", index: index)
        }
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.count <= maxLen else {
            throw AgentOpError(code: "validation_error", message: "\(label)超过 \(maxLen) 字", index: index)
        }
        return trimmed.isEmpty ? nil : trimmed
    }

    private static func requiredEnum(_ value: JSONValue?, label: String, allowed: Set<String>, index: Int) throws -> String {
        guard let raw = value?.stringValue?.trimmingCharacters(in: .whitespacesAndNewlines),
              allowed.contains(raw) else {
            let list = allowed.sorted().joined(separator: "/")
            throw AgentOpError(code: "validation_error", message: "\(label)必须为 \(list)", index: index)
        }
        return raw
    }

    private static func optionalDateTime(_ value: JSONValue?, label: String, index: Int) throws -> String? {
        guard let value, !value.isNull else { return nil }
        guard let raw = value.stringValue else {
            throw AgentOpError(code: "validation_error", message: "\(label)必须是 ISO 时间字符串", index: index)
        }
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty { return nil }
        guard let normalized = TaskRules.due(trimmed) else {
            throw AgentOpError(code: "validation_error", message: "\(label)格式无效，请使用 YYYY-MM-DDTHH:MM:SS", index: index)
        }
        return normalized
    }

    private static func optionalDateHint(_ value: JSONValue?, index: Int) throws -> String? {
        guard let value, !value.isNull else { return nil }
        guard let raw = value.stringValue else {
            throw AgentOpError(code: "validation_error", message: "due_date_hint 必须是 YYYY-MM-DD", index: index)
        }
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty { return nil }
        guard TermScheduleLogic.parseDateOnly(trimmed) != nil else {
            throw AgentOpError(code: "validation_error", message: "due_date_hint 格式无效，请使用 YYYY-MM-DD", index: index)
        }
        return trimmed
    }

    private static func optionalHTTPURL(_ value: JSONValue?, index: Int) throws -> String? {
        guard let value, !value.isNull else { return nil }
        guard let raw = value.stringValue else {
            throw AgentOpError(code: "validation_error", message: "url 必须是字符串或 null", index: index)
        }
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty { return nil }
        guard let url = URL(string: trimmed),
              let scheme = url.scheme?.lowercased(), ["http", "https"].contains(scheme),
              let host = url.host, !host.isEmpty, url.user == nil, url.password == nil else {
            throw AgentOpError(code: "validation_error", message: "url 仅允许 http/https 地址", index: index)
        }
        return trimmed
    }

    private static func typeLabel(_ type: String) -> String {
        ["homework": "作业", "exam": "考试", "notice": "通知", "course": "课程"][type] ?? type
    }

    private static func statusLabel(_ status: String) -> String {
        ["todo": "待处理", "done": "已完成", "unknown": "未知"][status] ?? status
    }
}

final class PendingPlanStore {
    let ttl: TimeInterval
    let maxCount: Int
    private var queue: [PendingTaskPlan] = []

    init(ttl: TimeInterval = 600, maxCount: Int = 20) {
        self.ttl = ttl
        self.maxCount = maxCount
    }

    func expire(now: Date = Date()) {
        queue.removeAll { now.timeIntervalSince($0.createdAt) >= ttl }
    }

    @discardableResult
    func insert(_ plan: PendingTaskPlan, now: Date = Date()) -> PendingTaskPlan {
        expire(now: now)
        if queue.count >= maxCount {
            queue.removeFirst(queue.count - maxCount + 1)
        }
        let stamped = PendingTaskPlan(
            id: plan.id,
            createdAt: now,
            summary: plan.summary,
            items: plan.items,
            operations: plan.operations,
            syncOverwriteRisk: plan.syncOverwriteRisk,
            targets: plan.targets
        )
        queue.append(stamped)
        return stamped
    }

    func take(id: String, now: Date = Date()) -> PendingTaskPlan? {
        expire(now: now)
        guard let idx = queue.firstIndex(where: { $0.id == id }) else { return nil }
        return queue.remove(at: idx)
    }

    @discardableResult
    func cancel(id: String, now: Date = Date()) -> Bool {
        take(id: id, now: now) != nil
    }

    func clear() {
        queue.removeAll()
    }

    func count(now: Date = Date()) -> Int {
        expire(now: now)
        return queue.count
    }
}
