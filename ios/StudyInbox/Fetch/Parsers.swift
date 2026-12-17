import Foundation
import CryptoKit

typealias Row = [String: Any]

func json(_ text: String) -> Row? {
    (try? JSONSerialization.jsonObject(with: Data(text.utf8))) as? Row
}

func field(_ row: Row, _ keys: String...) -> String? {
    keys.lazy.compactMap { key in
        (row[key] as? String ?? (row[key] as? NSNumber)?.stringValue)?
            .trimmingCharacters(in: .whitespacesAndNewlines)
    }.first { !$0.isEmpty }
}

extension String {
    func captures(_ pattern: String) -> [[String]] {
        guard let regex = try? NSRegularExpression(pattern: pattern, options: [.dotMatchesLineSeparators]) else { return [] }
        return regex.matches(in: self, range: NSRange(startIndex..., in: self)).map { match in
            (0..<match.numberOfRanges).map { Range(match.range(at: $0), in: self).map { String(self[$0]) } ?? "" }
        }
    }

    func capture(_ pattern: String) -> String? { captures(pattern).first?[1] }

    var htmlText: String {
        var text = replacingOccurrences(of: #"<[^>]+>"#, with: "", options: .regularExpression)
        for (entity, value) in [("&nbsp;", " "), ("&amp;", "&"), ("&quot;", "\""), ("&lt;", "<"), ("&gt;", ">"), ("&#39;", "'"), ("&apos;", "'")] {
            text = text.replacingOccurrences(of: entity, with: value)
        }
        for match in text.captures(#"&#(x[0-9a-fA-F]+|\d+);"#) {
            let value = match[1]
            if let number = value.hasPrefix("x") ? UInt32(value.dropFirst(), radix: 16) : UInt32(value),
               let scalar = UnicodeScalar(number) {
                text = text.replacingOccurrences(of: match[0], with: String(scalar))
            }
        }
        return text.trimmingCharacters(in: .whitespacesAndNewlines)
    }
}

func form(_ values: [(String, String)]) -> String {
    values.map { key, value in
        let allowed = CharacterSet(charactersIn: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._~")
        return "\(key)=\(value.addingPercentEncoding(withAllowedCharacters: allowed) ?? "")"
    }.joined(separator: "&")
}

private func dateValue(_ value: String?) -> String? {
    guard let value else { return nil }
    if let number = Double(value), number.isFinite, number > 0 {
        return TaskRules.clock(Date(timeIntervalSince1970: number > 100_000_000_000 ? number / 1000 : number))
    }
    return TaskRules.due(value)
}

enum YibanParser {
    static let root = "https://www.yooc.me"
    static func groups(_ body: String) -> [(String, String)] {
        (json(body)?["items"] as? [Row] ?? []).compactMap { row in
            guard let id = field(row, "url")?.capture(#"/group/(\d+)"#) else { return nil }
            return (id, courseName(field(row, "title") ?? "", fallback: "课群" + id))
        }
    }

    static func courseName(_ raw: String, fallback: String) -> String {
        var title = raw.htmlText.components(separatedBy: " - ").first ?? ""
        title = title.components(separatedBy: "|").first ?? ""
        if title.hasPrefix("课程 ") { title = String(title.dropFirst(3)) }
        title = title.trimmingCharacters(in: .whitespacesAndNewlines)
        return title.isEmpty ? fallback : title
    }

    static func homeworks(_ page: String) -> [(title: String, flow: String, link: String?)] {
        page.captures(#"<li\b[^>]*>(.*?)</li>"#).compactMap { row in
            guard let title = row[1].capture(#"<p class="hw-title"[^>]*>(.*?)</p>"#)?.htmlText, !title.isEmpty else { return nil }
            let href = row[1].capture(#"href="([^"]*/homework/\d+/detail)""#)
            let link = href.flatMap { URL(string: $0, relativeTo: URL(string: root))?.absoluteURL.absoluteString }
            return (title, row[1].capture(#"<p class="flow"[^>]*>(.*?)</p>"#)?.htmlText ?? "", link)
        }
    }

    static func tasks(_ id: String, _ name: String, _ homework: String, _ exams: String,
                      details: [String: String], now: String) -> [StudyTask] {
        let course = courseName((homework.isEmpty ? exams : homework).capture(#"<title>(.*?)</title>"#) ?? "", fallback: name)
        var tasks = homeworks(homework).map { row -> StudyTask in
            let detail = row.link.flatMap { details[$0] } ?? ""
            let native = row.link?.capture(#"/homework/(\d+)"#).map { "hw:\(id):\($0)" }
            var status = "unknown"
            if detail.capture(#"class="submit-hw"[^>]*value=["'](重新提交|修改提交|再次提交)["']"#) != nil {
                status = "done"
            } else if let text = detail.capture(#"<textarea\b[^>]*(?:name=["']content["']|class=["'][^"']*wygiwys[^"']*["'])[^>]*>(.*?)</textarea>"#) {
                status = text.htmlText.isEmpty ? "todo" : "done"
            } else if detail.contains("no-work") || detail.contains("未提交") ||
                        detail.capture(#"class="submit-hw"[^>]*value=["'](提交|提交作业)["']"#) != nil {
                status = "todo"
            }
            var task = StudyTask("yiban", native, "homework", row.title, course: course, status: status,
                                 url: row.link ?? "\(root)/group/\(id)/homeworks", kind: row.link == nil ? "course" : "detail", now: now)
            let pattern = #"截止时间：(\d{4}\.\d\d\.\d\d\s+\d\d:\d\d)"#
            task.due_at = dotted(row.flow.capture(pattern) ?? detail.capture(pattern))
            return task
        }
        for row in exams.captures(#"<li\b[^>]*data-exam-id="(\d+)"[^>]*>(.*?)</li>"#) {
            guard let title = row[2].capture(#"<p title="([^"]*)""#)?.htmlText, !title.isEmpty else { continue }
            let label = row[2].capture(#"<span class="status"[^>]*>(.*?)</span>"#)?.htmlText
                .trimmingCharacters(in: CharacterSet(charactersIn: "【】")) ?? ""
            let status = ["进行中": "todo", "未开始": "todo", "已完成": "done", "已结束": "done", "已过期": "done"][label] ?? "unknown"
            var task = StudyTask("yiban", "exam:\(id):\(row[1])", "exam", title, course: course, status: status,
                                 url: "https://exam.yooc.me/group/\(id)/exam/\(row[1])", kind: "detail", now: now)
            if let span = row[2].captures(#"(\d{4}\.\d\d\.\d\d \d\d:\d\d)\s*-\s*(\d{4}\.\d\d\.\d\d \d\d:\d\d)"#).first {
                task.start_at = dotted(span[1])
                task.due_at = dotted(span[2])
            }
            tasks.append(task)
        }
        return tasks
    }

    private static func dotted(_ value: String?) -> String? {
        TaskRules.due(value?.replacingOccurrences(of: ".", with: "-"))
    }
}

enum YuketangParser {
    static let root = "https://www.yuketang.cn"
    static func courseURL(_ cid: String) -> String { "\(root)/v2/web/studentLog/\(cid)?university_id=2962&platform_id=3" }

    static func identifier(_ value: String?) -> String? {
        guard let value, value.range(of: #"^[A-Za-z0-9_-]+$"#, options: .regularExpression) != nil else { return nil }
        return value
    }

    static func classrooms(_ body: String) -> [(String, String)]? {
        guard let data = json(body)?["data"] as? Row, let rows = data["list"] as? [Row] else { return nil }
        var seen = Set<String>()
        return rows.compactMap { row in
            guard let cid = identifier(field(row, "classroom_id")),
                  let title = field(row["course"] as? Row ?? [:], "name") ?? field(row, "name"),
                  seen.insert(cid).inserted else { return nil }
            return (cid, title)
        }
    }

    static func upcoming(_ body: String, now: String) -> [StudyTask] {
        let data = json(body)?["data"] as? Row ?? [:]
        return (data["upcomingExam"] as? [Row] ?? []).compactMap { row in
            guard let title = field(row, "title", "name", "exam_name") else { return nil }
            var task = StudyTask("yuketang", field(row, "id", "exam_id", "classroom_id"), "exam", title,
                                 course: field(row, "course_name", "classroom_name"), status: "todo", url: root + "/v2/web/index", now: now)
            task.start_at = dateValue(field(row, "start_time", "exam_start_time", "startTime"))
            task.due_at = dateValue(field(row, "end_time", "exam_end_time", "endTime", "start_time"))
            return task
        }
    }

    static func activities(_ cid: String, _ name: String, todos: [Row], logs: [Row], now: String) -> [StudyTask] {
        var seen = Set<String>()
        var tasks: [StudyTask] = []
        for (isTodo, rows) in [(true, todos), (false, logs)] {
            for row in rows {
                guard let title = field(row, isTodo ? "name" : "title") else { continue }
                let primary = identifier(field(row, isTodo ? "leaf_id" : "id"))
                let secondary = identifier(field(row, isTodo ? "leaf_type_id" : "courseware_id"))
                if let key = secondary ?? primary {
                    let inserted = seen.insert(key).inserted
                    if !isTodo && !inserted { continue }
                }
                let code = Int(field(row, "type") ?? "")
                let hint = ["作业", "实验", "报告", "论文"].contains(where: title.contains)
                let type: String
                switch code {
                case 5, 20: type = "exam"
                case 3 where !isTodo: type = "exam"
                case 4, 6: type = "homework"
                case 17 where !isTodo: type = "homework"
                case 9: type = "notice"
                case 14 where !isTodo: type = "course"
                default: type = hint ? "homework" : "course"
                }
                var rawStatus = field(row, type == "notice" ? "hasRead" : "is_finished")
                if code == 14 { rawStatus = field(row, "attend_status") ?? (rawStatus == "1" || rawStatus == "true" ? rawStatus : nil) }
                let status = isTodo ? "todo" : ["true": "done", "1": "done", "false": "todo", "0": "todo"][rawStatus ?? ""] ?? "unknown"
                let link = field(row, "link_url").flatMap { URL(string: $0) }
                let detail = isTodo && ["homework", "course"].contains(type) && link?.host == "www.yuketang.cn" &&
                    ["http", "https"].contains(link?.scheme ?? "")
                let kind = ["exam", "notice"].contains(type) ? "notice" : detail ? "detail" : "course"
                let prefix = isTodo ? "todo" : "act"
                var task = StudyTask("yuketang", "\(prefix):\(cid):\(primary ?? secondary ?? title)", type, title, course: name,
                                     status: status, url: detail ? link?.absoluteString : courseURL(cid), kind: kind, now: now)
                task.start_at = dateValue(type == "exam" ? field(row, "start_time", "exam_start_time", "startTime") :
                                          isTodo ? field(row, "publish_time_ts", "publish_time") : field(row, "create_time"))
                task.due_at = dateValue(isTodo ? field(row, "score_deadline_ts", "score_deadline", "end_time", "exam_end_time", "endTime") :
                                        field(row, "end_time", "deadline", "score_deadline", "exam_end_time", "endTime"))
                if !TaskRules.quiz(task) { tasks.append(task) }
            }
        }
        return tasks
    }
}

enum JwParser {
    static let root = "https://jwglxt.zstu.edu.cn/jwglxt"
    static let examPath = "/kwgl/kscx_cxXsksxxIndex.html"
    static let notice = root + examPath + "?gnmkdm=N358105&layout=default"

    static func examTime(_ raw: String?) -> (String?, String?) {
        if ["未放开", "不可查", "未公布", "待定", "暂未"].contains(where: (raw ?? "").contains) { return (nil, nil) }
        guard let m = raw?.captures(#"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?(?:\s*第\d+场)?\s*[（(\s]?\s*(\d{1,2})[:：](\d{2})(?:\s*[-~至]\s*(\d{1,2})[:：](\d{2}))?"#).first else { return (nil, nil) }
        let d = String(format: "%04d-%02d-%02d", Int(m[1]) ?? 0, Int(m[2]) ?? 0, Int(m[3]) ?? 0)
        func time(_ hour: String, _ minute: String) -> String? {
            guard let h = Int(hour), let min = Int(minute) else { return nil }
            return TaskRules.due(d + String(format: "T%02d:%02d:00", h, min))
        }
        return (time(m[4], m[5]), time(m[6], m[7]))
    }

    static func exams(_ rows: [Row], scores: [Row], batches: [String: [String]] = [:], now: String) -> [StudyTask] {
        let grades = scores.filter { row in
            field(row, "cjsfzf") != "是" && ["cj", "bfzcj"].contains { key in
                guard let score = field(row, key).flatMap(Double.init) else { return false }
                return score.isFinite && score > 0
            }
        }
        func ended(_ start: String?, _ end: String?) -> Bool {
            guard let start else { return false }
            if let end, end > start { return end <= now }
            return start.prefix(10) < now.prefix(10)
        }
        var seen = Set<String>()
        return rows.compactMap { row in
            let course = field(row, "kcmc") ?? ""
            let name = field(row, "ksmc") ?? ""
            guard !course.isEmpty || !name.isEmpty else { return nil }
            let title = name.isEmpty ? course : course.isEmpty || name.contains(course) ? name : name + " · " + course
            let seed = field(row, "sjbh") ?? [field(row, "xnm") ?? "", field(row, "xqm") ?? "", field(row, "kch") ?? "", name, course].joined(separator: "|")
            let digest = Insecure.SHA1.hash(data: Data(seed.utf8)).prefix(6).map { String(format: "%02x", $0) }.joined()
            guard seen.insert(digest).inserted else { return nil }
            var (start, end) = examTime(field(row, "kssj"))
            var done = ended(start, end) || grades.contains { score in
                let termMatches = (field(score, "xnm") == nil && field(score, "xqm") == nil) ||
                    (field(score, "xnm") == field(row, "xnm") && field(score, "xqm") == field(row, "xqm"))
                return termMatches && ["jxbmc", "kch", "kcmc"].contains { key in
                    field(row, key) != nil && field(row, key) == field(score, key)
                }
            }
            if !done, start == nil, !name.isEmpty {
                let sessions = batches[name] ?? batches.first { $0.key.hasPrefix(name) || name.hasPrefix($0.key) }?.value ?? []
                let times = sessions.map(examTime)
                if !times.isEmpty && times.allSatisfy({ ended($0.0, $0.1) }) {
                    done = true
                    if times.count == 1 { (start, end) = times[0] }
                }
            }
            var task = StudyTask("jw", "exam:" + digest, "exam", title, course: course.isEmpty ? nil : course,
                                 status: done ? "done" : "todo", url: notice, now: now)
            task.start_at = start
            task.due_at = start
            return task
        }
    }
}

enum MoocParser {
    static let root = "https://www.icourse163.org"
    static func exams(_ slug: String, _ name: String, _ term: String, _ body: String, now: String) -> [StudyTask] {
        let result = json(body)?["result"]
        let rows = result as? [Row] ?? (result as? Row)?["list"] as? [Row] ?? []
        return rows.compactMap { row in
            guard let title = field(row, "name", "title") else { return nil }
            let flags = ["finished", "submitted"].compactMap { field(row, $0) }
            let graded = row["userScore"].map { !($0 is NSNull) } ?? false
            let status = graded || flags.contains("1") || flags.contains("true") ? "done" :
                flags.contains("0") || flags.contains("false") ? "todo" : "unknown"
            var task = StudyTask("mooc", "exam:\(slug):\(field(row, "id", "examId") ?? title)", "exam", title,
                                 course: name, status: status, url: "\(root)/learn/\(slug)?tid=\(term)#/learn/examlist", now: now)
            task.start_at = dateValue(field(row, "startTime", "releaseTime"))
            task.due_at = dateValue(field(row, "deadline", "endTime"))
            return task
        }
    }
}

struct ChaoxingCourse {
    let name: String
    let id: String
    let classID: String
    let cpi: String
}

enum ChaoxingParser {
    static let root = "https://mooc1.chaoxing.com"
    static let statuses = ["未交": "todo", "未提交": "todo", "打回": "todo", "已打回": "todo", "重做": "todo",
                           "待批阅": "done", "已提交": "done", "已完成": "done", "已批阅": "done",
                           "未开始": "todo", "待做": "todo", "已结束": "done", "已过期": "done"]

    static func courses(_ body: String) -> [ChaoxingCourse]? {
        guard let root = json(body), field(root, "result") != "0" else { return nil }
        return (root["channelList"] as? [Row] ?? []).compactMap { row in
            guard let content = row["content"] as? Row, let course = content["course"] as? Row,
                  let first = (course["data"] as? [Row])?.first, let name = field(first, "name"),
                  let id = field(first, "id"), let classID = field(content, "id") else { return nil }
            return ChaoxingCourse(name: name, id: id, classID: classID, cpi: field(content, "cpi") ?? "")
        }
    }

    static func hidden(_ page: String) -> [String: String] {
        var fields: [String: String] = [:]
        for input in page.captures(#"(?i)<input\b([^>]*)>"#) {
            guard let value = input[1].capture(#"(?i)\bvalue=["']([^"']*)["']"#)?.htmlText else { continue }
            for key in input[1].captures(#"(?i)\b(?:id|name)=["']([^"']+)["']"#) where fields[key[1]] == nil {
                fields[key[1]] = value
            }
        }
        return fields
    }

    static func middle(_ c: ChaoxingCourse) -> String {
        root + "/mooc-ans/visit/stucoursemiddle?" + form([("courseid", c.id), ("clazzid", c.classID), ("vc", "1"),
                                                        ("cpi", c.cpi), ("ismooc2", "1"), ("v", "2")])
    }

    static func list(_ c: ChaoxingCourse, html: String, url: String, exams: Bool) -> String? {
        let fields = hidden(html)
        let cpi = fields["cpi"].flatMap { $0.isEmpty ? nil : $0 } ?? c.cpi
        guard let enc = fields[exams ? "examEnc" : "workEnc"], !enc.isEmpty, !cpi.isEmpty else { return nil }
        if !exams && (fields["enc"] ?? "").isEmpty && url.capture(#"[?&]enc=([^&]+)"#) == nil { return nil }
        let path = exams ? "/exam-ans/mooc2/exam/exam-list?" : "/mooc2/work/list?"
        return root + path + form([(exams ? "courseid" : "courseId", c.id), (exams ? "clazzid" : "classId", c.classID),
                                   ("cpi", cpi), ("ut", "s"), ("enc", enc)])
    }

    static func tasks(_ page: String, _ c: ChaoxingCourse, exams: Bool, now: String) -> [StudyTask] {
        page.captures(#"<li\b([^>]*)>(.*?)</li>"#).compactMap { row in
            let block = row[2]
            guard let raw = block.capture(#"<p[^>]*class="[^"]*overHidden2[^"]*"[^>]*>(.*?)</p>"#) ??
                    (exams ? block.capture(#"title="([^"]+)""#) : nil), !raw.htmlText.isEmpty else { return nil }
            let title = raw.htmlText
            let label = block.capture(#"<p[^>]*class="[^"]*status[^"]*"[^>]*>(.*?)</p>"#)?.htmlText ?? ""
            var status = statuses[label] ?? "unknown"
            let native: String?
            let url: String
            let text = block.replacingOccurrences(of: #"<[^>]+>"#, with: " ", options: .regularExpression).htmlText
            var due = remaining(text, now: now)
            if exams {
                let onclick = block.capture(#"onclick="([^"]*)""#)?.htmlText ?? ""
                let start = onclick.capture(#"goTest\(([^)]*)\)"#)
                guard let rawArgs = start ?? onclick.capture(#"viewExamAnswer\(([^)]*)\)"#) else { return nil }
                let args = rawArgs.components(separatedBy: ",").map { $0.trimmingCharacters(in: CharacterSet(charactersIn: " '\"")) }
                guard args.count >= (start == nil ? 2 : 5) else { return nil }
                let examID = args[start == nil ? 0 : 1]
                native = "exam:\(c.id):\(examID)"
                var query = [("courseId", c.id), ("classId", c.classID), ("examId", examID), ("cpi", c.cpi)]
                if start == nil { query.append(("examAnswerId", args[1])) }
                url = root + (start == nil ? "/exam-ans/exam/test/look?" : "/exam-ans/exam/test/examcode/examnotes?") + form(query)
                if start != nil { due = JwParser.examTime(args[3]).0 }
                status = statuses[label] ?? (start == nil ? "done" : "todo")
            } else {
                guard let href = row[1].capture(#"\bdata="([^"]+)""#)?.htmlText else { return nil }
                native = href.capture(#"workId=(\d+)"#).map { c.id + ":" + $0 }
                url = href.hasPrefix("/") ? root + href : href
            }
            var task = StudyTask("chaoxing", native, exams ? "exam" : "homework", title, course: c.name,
                                 status: status, url: url, kind: "detail", now: now)
            task.due_at = due
            return TaskRules.quiz(task) ? nil : task
        }
    }

    private static func remaining(_ text: String, now: String) -> String? {
        guard let match = text.captures(#"剩余\s*(?:(\d+)\s*天\s*)?(?:(\d+)\s*小时\s*)?(?:(\d+)\s*分钟?)?"#)
            .first(where: { !$0.dropFirst().allSatisfy(\.isEmpty) }),
              let date = TaskRules.formatter().date(from: now) else { return nil }
        let offset = (Double(match[1]) ?? 0) * 86400 + (Double(match[2]) ?? 0) * 3600 + (Double(match[3]) ?? 0) * 60
        guard offset.isFinite, offset < 3_153_600_000 else { return nil }
        return TaskRules.formatter("yyyy-MM-dd'T'HH:mm").string(from: date.addingTimeInterval(offset)) + ":00"
    }
}
