import Foundation
import CryptoKit

struct StudyTask: Codable, Identifiable, Equatable {
    var id: String
    var source: String
    var native_id: String?
    var type: String
    var title: String
    var course: String?
    var start_at: String?
    var due_at: String?
    var due_date_hint: String?
    var status: String
    var url: String?
    var url_kind: String?
    var source_state: String? = "ok"
    var last_synced_at: String?
    var confirmed_at: String?
    var created_at: String?
    var updated_at: String?

    static let sharedTypes: Set<String> = ["homework", "exam", "notice"]

    init(_ source: String, _ nativeID: String?, _ type: String, _ title: String, course: String? = nil,
         status: String = "unknown", url: String? = nil, kind: String = "notice", now: String = TaskRules.clock()) {
        self.source = source
        native_id = nativeID
        self.type = type
        self.title = title
        self.course = course
        self.status = status
        self.url = url
        url_kind = kind
        last_synced_at = now
        created_at = now
        updated_at = now
        id = TaskIdentity.make(source, nativeID, title, course, type)
    }

    var shared: Bool { Self.sharedTypes.contains(type) }
}

enum TaskIdentity {
    static func make(_ source: String, _ nativeID: String?, _ title: String, _ course: String?, _ type: String) -> String {
        if let nativeID, !nativeID.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return "\(source):\(nativeID)" }
        let json = "[" + [source, title, course ?? "", type].map(quote).joined(separator: ", ") + "]"
        return Insecure.SHA1.hash(data: Data(json.utf8)).prefix(6).map { String(format: "%02x", $0) }.joined()
    }

    private static func quote(_ value: String) -> String {
        let escapes: [UInt16: String] = [8: "\\b", 9: "\\t", 10: "\\n", 12: "\\f", 13: "\\r", 34: "\\\"", 92: "\\\\"]
        return "\"" + value.utf16.map { unit in
            if let escape = escapes[unit] { return escape }
            if (32...126).contains(unit), let scalar = UnicodeScalar(unit) { return String(scalar) }
            return String(format: "\\u%04x", unit)
        }.joined() + "\""
    }
}

enum TaskRules {
    static func formatter(_ format: String = "yyyy-MM-dd'T'HH:mm:ss") -> DateFormatter {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = TimeZone(secondsFromGMT: 8 * 3600)
        formatter.dateFormat = format
        return formatter
    }

    static func clock(_ date: Date = Date()) -> String { formatter().string(from: date) }

    static func due(_ value: String?) -> String? {
        guard let value else { return nil }
        var text = value.trimmingCharacters(in: .whitespacesAndNewlines).replacingOccurrences(of: " ", with: "T")
        if text.range(of: #"^\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d(\.\d+)?)?(Z|[+-]\d\d:\d\d)?$"#,
                      options: .regularExpression) == nil { return nil }
        if text.count == 16 { text += ":00" }
        else if text.range(of: #"^\d{4}-\d\d-\d\dT\d\d:\d\d(Z|[+-]\d\d:\d\d)$"#, options: .regularExpression) != nil {
            text.insert(contentsOf: ":00", at: text.index(text.startIndex, offsetBy: 16))
        }
        if text.count > 19 && (text.hasSuffix("Z") || text.range(of: #"[+-]\d\d:\d\d$"#, options: .regularExpression) != nil) {
            let iso = ISO8601DateFormatter()
            if text.contains(".") { iso.formatOptions.insert(.withFractionalSeconds) }
            return iso.date(from: text).map(clock)
        }
        return formatter().date(from: String(text.prefix(19))).map(clock)
    }

    static func quiz(_ task: StudyTask) -> Bool {
        guard task.type == "homework", ["chaoxing", "yuketang"].contains(task.source),
              !["作业", "实验", "报告", "论文", "设计", "汇报"].contains(where: task.title.contains) else { return false }
        return ["练习", "测验", "测试", "习题", "小测", "自测"].contains(where: task.title.contains)
    }

    static func merge(_ old: StudyTask?, _ incoming: StudyTask, now: String) -> StudyTask {
        var task = incoming
        task.start_at = due(task.start_at)
        task.due_at = due(task.due_at)
        if task.due_at != nil { task.due_date_hint = nil }
        task.created_at = old?.created_at ?? task.created_at ?? now
        task.updated_at = now
        if old?.status == "done", let confirmed = old?.confirmed_at, !confirmed.isEmpty {
            task.status = "done"
            task.confirmed_at = confirmed
        }
        return task
    }

    static func prune(_ task: StudyTask, now: Date) -> Bool {
        if quiz(task) { return true }
        if task.status == "done", ["homework", "notice"].contains(task.type) {
            return task.due_at.map { $0 < clock(now) } ?? true
        }
        guard task.type == "exam" else { return false }
        let start = task.start_at.flatMap(formatter().date(from:))
        let due = task.due_at.flatMap(formatter().date(from:))
        var ended = due
        if let start, due.map({ $0 <= start }) ?? true {
            let midnight = formatter("yyyy-MM-dd")
            ended = midnight.date(from: midnight.string(from: start))?.addingTimeInterval(86400)
        }
        return ended.map { $0 < now.addingTimeInterval(-7 * 86400) } ?? false
    }
}
