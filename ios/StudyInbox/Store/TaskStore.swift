import Foundation
import SQLite3

struct StoredOp: Codable {
    let platform: String
    let wire: DeviceOp
}

struct TaskState {
    var tasks: [String: StudyTask] = [:]
    var ignored: [String: String] = [:]
    var deleted: [String: String] = [:]
    var meta: [String: String] = [:]
    var pending: [(String, StoredOp)] = []

    mutating func ingest(_ items: [StudyTask], at date: Date = Date()) {
        let now = TaskRules.clock(date)
        let localStatus = Set(pending.compactMap { $0.1.wire.op == "status" ? $0.1.wire.id : nil })
        for task in items where deleted[task.id] == nil && !TaskRules.quiz(task) {
            let old = tasks[task.id]
            var merged = TaskRules.merge(old, task, now: now)
            // An explicit reopen must survive a stale platform snapshot, even if the PC is offline.
            let overrides = meta["pc.status_overrides." + task.source]?.split(separator: "\n") ?? []
            if (localStatus.contains(task.id) || overrides.contains(Substring(task.id))), let old {
                merged.status = old.status
                merged.confirmed_at = old.confirmed_at
            }
            tasks[task.id] = merged
        }
        let outstanding = Set(pending.map { $0.1.wire.id })
        tasks = tasks.filter { key, task in
            ignored[key] != nil || outstanding.contains(key) || !TaskRules.prune(task, now: date)
        }
    }

    mutating func edit(_ task: StudyTask, operation: DeviceOp, enqueue: Bool = true) {
        switch operation.op {
        case "status":
            guard var current = tasks[task.id], let status = operation.status else { return }
            current.status = status
            current.updated_at = TaskRules.clock()
            current.confirmed_at = status == "done" ? current.confirmed_at ?? current.updated_at : nil
            tasks[task.id] = current
        case "ignore":
            guard deleted[task.id] == nil else { return }
            ignored[task.id] = task.source
        case "unignore":
            ignored.removeValue(forKey: task.id)
        case "delete":
            tasks.removeValue(forKey: task.id)
            ignored.removeValue(forKey: task.id)
            deleted[task.id] = task.source
            if enqueue { pending.removeAll { $0.1.wire.id == task.id } }
        default: return
        }
        if enqueue && task.shared && Platform(rawValue: task.source) != nil {
            pending.append((UUID().uuidString, StoredOp(platform: task.source, wire: operation)))
        }
    }

    func syncSnapshot(platform: String, fetched: [StudyTask]) -> [StudyTask] {
        var items = tasks.filter { $0.value.source == platform && $0.value.shared }
        for task in fetched where task.source == platform && task.shared && deleted[task.id] == nil && !TaskRules.quiz(task) {
            // Include fetched completions even when local retention has already pruned them.
            items[task.id] = task
        }
        return Array(items.values)
    }

    mutating func accept(_ response: DeviceResponse, sent: Set<String>) {
        let platform = response.platform
        meta["pc.status_overrides." + platform] = response.status_overrides?.joined(separator: "\n")
        let previous = tasks
        let knownLocal = Set(tasks.values.filter { !$0.shared }.map(\.id))
        tasks = tasks.filter { $0.value.source != platform || !$0.value.shared }
        pending.removeAll { sent.contains($0.0) }
        ignored = ignored.filter { $0.value != platform || knownLocal.contains($0.key) }
        for id in response.ignored where !knownLocal.contains(id) { ignored[id] = platform }
        for id in response.deleted where !knownLocal.contains(id) {
            deleted[id] = platform
            ignored.removeValue(forKey: id)
        }
        for task in response.items where deleted[task.id] == nil { tasks[task.id] = task }
        for (_, pendingOp) in pending where pendingOp.platform == platform {
            let wire = pendingOp.wire
            if let task = tasks[wire.id] ?? previous[wire.id], deleted[wire.id] == nil {
                if tasks[wire.id] == nil { tasks[wire.id] = task }
                edit(task, operation: wire, enqueue: false)
            }
        }
        meta["revision"] = String(response.revision)
    }
}

struct DatabaseError: LocalizedError {
    let errorDescription: String?
}

final class TaskStore {
    let url: URL
    private var db: OpaquePointer?
    private static let transient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)

    init(url: URL) throws {
        self.url = url
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        guard sqlite3_open(url.path, &db) == SQLITE_OK else {
            sqlite3_close(db)
            db = nil
            throw DatabaseError(errorDescription: "无法打开本地数据库")
        }
        do {
            for table in ["tasks", "ignored", "deleted", "meta", "pending_ops"] {
                try execute("CREATE TABLE IF NOT EXISTS \(table) (id TEXT PRIMARY KEY, value TEXT NOT NULL)")
            }
        } catch {
            sqlite3_close(db)
            db = nil
            throw error
        }
    }

    deinit { sqlite3_close(db) }

    func load() throws -> TaskState {
        var state = TaskState()
        state.tasks = Dictionary(uniqueKeysWithValues: try rows("tasks", as: StudyTask.self))
        state.ignored = Dictionary(uniqueKeysWithValues: try rows("ignored", as: String.self))
        state.deleted = Dictionary(uniqueKeysWithValues: try rows("deleted", as: String.self))
        state.meta = Dictionary(uniqueKeysWithValues: try rows("meta", as: String.self))
        state.pending = try rows("pending_ops", as: StoredOp.self)
        return state
    }

    func save(_ state: TaskState) throws {
        try execute("BEGIN IMMEDIATE")
        do {
            try replace("tasks", Array(state.tasks))
            try replace("ignored", Array(state.ignored))
            try replace("deleted", Array(state.deleted))
            try replace("meta", Array(state.meta))
            try replace("pending_ops", state.pending)
            try execute("COMMIT")
        } catch {
            try? execute("ROLLBACK")
            throw error
        }
    }

    private func rows<Value: Decodable>(_ table: String, as _: Value.Type) throws -> [(String, Value)] {
        var rows: [(String, Value)] = []
        try statement("SELECT id, value FROM \(table) ORDER BY rowid") { query in
            var result = sqlite3_step(query)
            while result == SQLITE_ROW {
                let key = String(cString: sqlite3_column_text(query, 0))
                let value = String(cString: sqlite3_column_text(query, 1))
                rows.append((key, try JSONDecoder().decode(Value.self, from: Data(value.utf8))))
                result = sqlite3_step(query)
            }
            guard result == SQLITE_DONE else { throw failure() }
        }
        return rows
    }

    private func replace<Value: Encodable>(_ table: String, _ rows: [(String, Value)]) throws {
        try execute("DELETE FROM \(table)")
        try statement("INSERT INTO \(table) (id, value) VALUES (?, ?)") { query in
            for (key, value) in rows {
                let json = String(decoding: try JSONEncoder().encode(value), as: UTF8.self)
                guard sqlite3_bind_text(query, 1, key, -1, Self.transient) == SQLITE_OK,
                      sqlite3_bind_text(query, 2, json, -1, Self.transient) == SQLITE_OK,
                      sqlite3_step(query) == SQLITE_DONE, sqlite3_reset(query) == SQLITE_OK else { throw failure() }
            }
        }
    }

    private func execute(_ sql: String) throws {
        guard sqlite3_exec(db, sql, nil, nil, nil) == SQLITE_OK else { throw failure() }
    }

    private func statement(_ sql: String, _ body: (OpaquePointer?) throws -> Void) throws {
        var query: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &query, nil) == SQLITE_OK else { throw failure() }
        defer { sqlite3_finalize(query) }
        try body(query)
    }

    private func failure() -> DatabaseError {
        DatabaseError(errorDescription: String(cString: sqlite3_errmsg(db)))
    }
}
