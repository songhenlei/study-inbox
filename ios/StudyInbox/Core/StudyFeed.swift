import Foundation

enum StudyCategory: String, CaseIterable {
    case homework = "作业", exams = "考试", online = "网课"
}

enum StudyFilter: String, CaseIterable {
    case all = "全部", unfinished = "未完成", week = "7天内"
}

extension OnlineCourse {
    var taskID: String { source + ":course:" + course_id }
}

extension StudyTask {
    var typeLabel: String {
        ["homework": "作业", "exam": "考试", "notice": "通知", "course": "网课"][type] ?? type
    }

    var sourceLabel: String {
        source == "manual" ? "手动" : Platform(rawValue: source)?.label ?? source
    }

    var platformURL: URL? {
        guard let url, let link = URL(string: url), ["https", "http"].contains(link.scheme?.lowercased() ?? ""),
              link.host != nil else { return nil }
        return link
    }

    var openLabel: String {
        if type == "exam" && url_kind == "notice" { return "查看考试通知" }
        if type == "course" { return "打开网课" }
        if url_kind == "detail" && type == "homework" { return "打开作业" }
        if url_kind == "detail" && type == "exam" { return status == "done" ? "查看考试" : "打开考试" }
        return "打开原平台"
    }
}

struct StudyItem: Identifiable {
    var id: String { task.id }
    let task: StudyTask
    let date: Date?
    private let examEnd: Date?
    let done: Bool
    let ongoing: Bool
    let withinWeek: Bool

    init(_ task: StudyTask, now: Date, formatter: DateFormatter) {
        func parse(_ value: String?) -> Date? {
            guard let value else { return nil }
            if value.count == 19, let date = formatter.date(from: value) { return date }
            return TaskRules.due(value).flatMap { formatter.date(from: $0) }
        }
        self.task = task
        let calendar = TermScheduleLogic.calendar
        let start = task.type == "exam" ? parse(task.start_at) : nil
        let due = parse(task.due_at)
        let reference = start ?? due
        date = reference
        if let start, let due, due > start {
            examEnd = due
        } else {
            examEnd = nil
        }
        var ended = task.status == "done"
        if task.type == "exam" {
            // An exam without a valid end time remains open until local midnight.
            if let start, due.map({ $0 <= start }) ?? true {
                ended = ended || now >= calendar.startOfDay(for: start).addingTimeInterval(86400)
            } else if let due {
                ended = ended || now >= due
            }
        }
        done = ended
        ongoing = !ended && (start.map { $0 <= now } ?? false)
        // Same Beijing day boundary as web getBounds(now).later (through the seventh day).
        let end = calendar.startOfDay(for: now).addingTimeInterval(8 * 86400)
        withinWeek = reference.map { $0 < end } ?? false
    }

    func matches(_ filter: StudyFilter, showDone: Bool) -> Bool {
        switch filter {
        case .unfinished: return !done
        case .all: return showDone || !done
        case .week: return withinWeek && (!done || (showDone && task.type != "exam"))
        }
    }

    func timeLabel(now: Date) -> String {
        if task.type == "course" { return "" }
        guard let date else {
            if let hint = task.due_date_hint, !hint.isEmpty { return hint + " · 具体时间未定" }
            return task.type == "exam" ? "时间未公布" : "无截止时间"
        }
        let stamp = TaskRules.formatter("MM.dd HH:mm").string(from: date)
        if let examEnd {
            let sameDay = TermScheduleLogic.calendar.isDate(date, inSameDayAs: examEnd)
            let end = TaskRules.formatter(sameDay ? "HH:mm" : "MM.dd HH:mm").string(from: examEnd)
            return "\(stamp)–\(end)"
        }
        let action = task.type == "exam" && task.start_at != nil ? "开考" : "截止"
        if done || ongoing { return "\(stamp) \(action)" }
        let seconds = Int(date.timeIntervalSince(now))
        if seconds < 0 { return "\(stamp) · 已过期" }
        let days = seconds / 86400
        let hours = seconds / 3600 % 24
        let left = [days > 0 ? "\(days) 天" : nil, hours > 0 ? "\(hours) 小时" : nil]
            .compactMap { $0 }.joined(separator: " ")
        return "\(stamp) \(action) · 还剩" + (left.isEmpty ? "不到 1 小时" : " " + left)
    }
}

struct StudyFeed {
    let homework: [StudyItem]
    let exams: [StudyItem]
    let courses: [OnlineCourse]
    let localCourses: [StudyItem]

    init(state: TaskState, online: [OnlineCourse], now: Date) {
        let formatter = TaskRules.formatter()
        let items = state.tasks.values
            .filter { state.ignored[$0.id] == nil && state.deleted[$0.id] == nil }
            .map { StudyItem($0, now: now, formatter: formatter) }
            .sorted(by: Self.earlier)
        homework = items.filter {
            ["homework", "notice"].contains($0.task.type) && ($0.date.map { $0 >= now } ?? true)
        }
        exams = items.filter { $0.task.type == "exam" }
        courses = online.filter { state.ignored[$0.taskID] == nil && state.deleted[$0.taskID] == nil }
        let remoteIDs = Set(online.map(\.taskID))
        localCourses = items.filter { $0.task.type == "course" && !remoteIDs.contains($0.id) }
    }

    static func ignored(_ state: TaskState, now: Date) -> [StudyItem] {
        let formatter = TaskRules.formatter()
        return state.ignored.keys.compactMap { state.tasks[$0] }
            .map { StudyItem($0, now: now, formatter: formatter) }
            .sorted(by: earlier)
    }

    private static func earlier(_ a: StudyItem, _ b: StudyItem) -> Bool {
        (a.date ?? .distantFuture, a.task.title, a.id) < (b.date ?? .distantFuture, b.task.title, b.id)
    }
}
