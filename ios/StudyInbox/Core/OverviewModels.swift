import Foundation

extension KeyedDecodingContainer {
    func decodeFlexibleStringIfPresent(forKey key: Key) -> String? {
        guard contains(key) else { return nil }
        if (try? decodeNil(forKey: key)) == true { return nil }
        if let str = try? decode(String.self, forKey: key) { return str }
        if let intVal = try? decode(Int.self, forKey: key) { return String(intVal) }
        if let doubleVal = try? decode(Double.self, forKey: key), doubleVal.isFinite {
            if let integer = Int(exactly: doubleVal) { return String(integer) }
            return String(doubleVal)
        }
        return nil
    }
}

struct OverviewResponse: Codable {
    var ok: Bool
    var revision: Int
    var generated_at: String?
    var term: TermPayload?
    var timetable: [TimetableRow]
    var schedule: [ScheduleEvent]
    var exams: [OverviewExam]
    var grades: [GradeRow]
    var academic_summary: AcademicSummaryPayload?
    var innovation_credits: InnovationCreditsPayload?
    var online_courses: OnlineCoursesPayload?

    enum CodingKeys: String, CodingKey {
        case ok, revision, generated_at, term, timetable, schedule, exams, grades
        case academic_summary, innovation_credits, online_courses
    }

    init(
        ok: Bool = true,
        revision: Int = 0,
        generated_at: String? = nil,
        term: TermPayload? = nil,
        timetable: [TimetableRow] = [],
        schedule: [ScheduleEvent] = [],
        exams: [OverviewExam] = [],
        grades: [GradeRow] = [],
        academic_summary: AcademicSummaryPayload? = nil,
        innovation_credits: InnovationCreditsPayload? = nil,
        online_courses: OnlineCoursesPayload? = nil
    ) {
        self.ok = ok
        self.revision = revision
        self.generated_at = generated_at
        self.term = term
        self.timetable = timetable
        self.schedule = schedule
        self.exams = exams
        self.grades = grades
        self.academic_summary = academic_summary
        self.innovation_credits = innovation_credits
        self.online_courses = online_courses
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        ok = try c.decode(Bool.self, forKey: .ok)
        revision = try c.decode(Int.self, forKey: .revision)
        generated_at = try c.decodeIfPresent(String.self, forKey: .generated_at)
        term = try c.decodeIfPresent(TermPayload.self, forKey: .term)
        timetable = try c.decodeIfPresent([TimetableRow].self, forKey: .timetable) ?? []
        schedule = try c.decodeIfPresent([ScheduleEvent].self, forKey: .schedule) ?? []
        exams = try c.decodeIfPresent([OverviewExam].self, forKey: .exams) ?? []
        grades = try c.decodeIfPresent([GradeRow].self, forKey: .grades) ?? []
        academic_summary = try c.decodeIfPresent(AcademicSummaryPayload.self, forKey: .academic_summary)
        innovation_credits = try c.decodeIfPresent(InnovationCreditsPayload.self, forKey: .innovation_credits)
        online_courses = try c.decodeIfPresent(OnlineCoursesPayload.self, forKey: .online_courses)
    }
}

struct TermCalendar: Codable, Equatable {
    var start: String?
    var end: String?
    var weeks: Int?
    var current_week: Int?
}

struct TermPayload: Codable, Equatable {
    var configured: Bool?
    var manual: Bool?
    var start: String?
    var weeks: Int?
    var times: [String]?
    var duration: Int?
    var calendar: TermCalendar?
}

struct TimetableAlternate: Codable, Equatable {
    var weeks: String?
    var teacher: String?
    var week_numbers: [Int]?
    var note: String?
}

struct TimetableRow: Codable, Identifiable, Equatable {
    var entryID: Int?
    var day: Int
    var start: Int
    var end: Int
    var name: String
    var weeks: String
    var week_numbers: [Int]?
    var room: String?
    var teacher: String?
    var kch: String?
    var credit: String?
    var note: String?
    var source: String?
    var updated_at: String?
    var alternates: [TimetableAlternate]?
    var alternate_ids: [Int]?

    var id: String {
        if let entryID { return "tt-\(entryID)" }
        return "tt-\(day)-\(start)-\(end)-\(name)-\(weeks)"
    }

    enum CodingKeys: String, CodingKey {
        case entryID = "id"
        case day, start, end, name, weeks, week_numbers, room, teacher, kch, credit, note, source, updated_at
        case alternates, alternate_ids
    }

    init(
        entryID: Int? = nil,
        day: Int,
        start: Int,
        end: Int,
        name: String,
        weeks: String,
        week_numbers: [Int]? = nil,
        room: String? = nil,
        teacher: String? = nil,
        kch: String? = nil,
        credit: String? = nil,
        note: String? = nil,
        source: String? = nil,
        updated_at: String? = nil,
        alternates: [TimetableAlternate]? = nil,
        alternate_ids: [Int]? = nil
    ) {
        self.entryID = entryID
        self.day = day
        self.start = start
        self.end = end
        self.name = name
        self.weeks = weeks
        self.week_numbers = week_numbers
        self.room = room
        self.teacher = teacher
        self.kch = kch
        self.credit = credit
        self.note = note
        self.source = source
        self.updated_at = updated_at
        self.alternates = alternates
        self.alternate_ids = alternate_ids
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        entryID = try c.decodeIfPresent(Int.self, forKey: .entryID)
        day = try c.decode(Int.self, forKey: .day)
        start = try c.decode(Int.self, forKey: .start)
        end = try c.decode(Int.self, forKey: .end)
        name = try c.decode(String.self, forKey: .name)
        weeks = try c.decode(String.self, forKey: .weeks)
        week_numbers = try c.decodeIfPresent([Int].self, forKey: .week_numbers)
        room = try c.decodeIfPresent(String.self, forKey: .room)
        teacher = try c.decodeIfPresent(String.self, forKey: .teacher)
        kch = c.decodeFlexibleStringIfPresent(forKey: .kch)
        credit = c.decodeFlexibleStringIfPresent(forKey: .credit)
        note = try c.decodeIfPresent(String.self, forKey: .note)
        source = try c.decodeIfPresent(String.self, forKey: .source)
        updated_at = try c.decodeIfPresent(String.self, forKey: .updated_at)
        alternates = try c.decodeIfPresent([TimetableAlternate].self, forKey: .alternates)
        alternate_ids = try c.decodeIfPresent([Int].self, forKey: .alternate_ids)
    }
}

struct ScheduleEvent: Codable, Identifiable, Equatable {
    var id: Int
    var title: String
    var start_at: String
    var end_at: String
    var location: String?
    var note: String?
    var source: String?
    var created_at: String?
    var updated_at: String?
}

struct ScheduleWriteInput: Encodable, Equatable {
    var title: String
    var start_at: String
    var end_at: String
    var location: String?
    var note: String?

    enum CodingKeys: String, CodingKey {
        case title, start_at, end_at, location, note
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(title, forKey: .title)
        try c.encode(start_at, forKey: .start_at)
        try c.encode(end_at, forKey: .end_at)
        let loc = location?.trimmingCharacters(in: .whitespacesAndNewlines)
        if let loc, !loc.isEmpty { try c.encode(loc, forKey: .location) } else { try c.encodeNil(forKey: .location) }
        let trimmedNote = note?.trimmingCharacters(in: .whitespacesAndNewlines)
        if let trimmedNote, !trimmedNote.isEmpty { try c.encode(trimmedNote, forKey: .note) } else { try c.encodeNil(forKey: .note) }
    }
}

struct OverviewExam: Codable, Identifiable, Equatable {
    var id: String
    var title: String
    var course: String?
    var start_at: String?
    var due_at: String?
    var status: String?
    var url: String?
}

struct GradeRow: Codable, Identifiable, Equatable {
    var source: String?
    var course: String
    var score: String
    var max_score: String?
    var class_avg: String?
    var attendance: String?
    var gpa: String?
    var gpa_credit: String?
    var credit: String?
    var updated_at: String?
    var ignored: Bool?

    var id: String { "\(source ?? "jw")|\(course)" }

    enum CodingKeys: String, CodingKey {
        case source, course, score, max_score, class_avg, attendance, gpa, gpa_credit, credit, updated_at, ignored
    }

    init(
        source: String? = "jw",
        course: String,
        score: String,
        max_score: String? = nil,
        class_avg: String? = nil,
        attendance: String? = nil,
        gpa: String? = nil,
        gpa_credit: String? = nil,
        credit: String? = nil,
        updated_at: String? = nil,
        ignored: Bool? = nil
    ) {
        self.source = source
        self.course = course
        self.score = score
        self.max_score = max_score
        self.class_avg = class_avg
        self.attendance = attendance
        self.gpa = gpa
        self.gpa_credit = gpa_credit
        self.credit = credit
        self.updated_at = updated_at
        self.ignored = ignored
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        source = try c.decodeIfPresent(String.self, forKey: .source)
        course = try c.decode(String.self, forKey: .course)
        score = c.decodeFlexibleStringIfPresent(forKey: .score) ?? ""
        max_score = c.decodeFlexibleStringIfPresent(forKey: .max_score)
        class_avg = c.decodeFlexibleStringIfPresent(forKey: .class_avg)
        attendance = c.decodeFlexibleStringIfPresent(forKey: .attendance)
        gpa = c.decodeFlexibleStringIfPresent(forKey: .gpa)
        gpa_credit = c.decodeFlexibleStringIfPresent(forKey: .gpa_credit)
        credit = c.decodeFlexibleStringIfPresent(forKey: .credit)
        updated_at = try c.decodeIfPresent(String.self, forKey: .updated_at)
        ignored = try c.decodeIfPresent(Bool.self, forKey: .ignored)
    }
}

struct AcademicSummaryPayload: Codable, Equatable {
    var source: String?
    var source_label: String?
    var summary: AcademicSummaryDetail?
}

struct AcademicSummaryDetail: Codable, Equatable {
    var source: String?
    var gpa: String?
    var earned_credits: String?
    var required_credits: String?
    var missing_credits: String?
    var scope: String?
    var fetched_at: String?
    var updated_at: String?

    enum CodingKeys: String, CodingKey {
        case source, gpa, earned_credits, required_credits, missing_credits, scope, fetched_at, updated_at
    }

    init(
        source: String? = nil,
        gpa: String? = nil,
        earned_credits: String? = nil,
        required_credits: String? = nil,
        missing_credits: String? = nil,
        scope: String? = nil,
        fetched_at: String? = nil,
        updated_at: String? = nil
    ) {
        self.source = source
        self.gpa = gpa
        self.earned_credits = earned_credits
        self.required_credits = required_credits
        self.missing_credits = missing_credits
        self.scope = scope
        self.fetched_at = fetched_at
        self.updated_at = updated_at
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        source = try c.decodeIfPresent(String.self, forKey: .source)
        gpa = c.decodeFlexibleStringIfPresent(forKey: .gpa)
        earned_credits = c.decodeFlexibleStringIfPresent(forKey: .earned_credits)
        required_credits = c.decodeFlexibleStringIfPresent(forKey: .required_credits)
        missing_credits = c.decodeFlexibleStringIfPresent(forKey: .missing_credits)
        scope = try c.decodeIfPresent(String.self, forKey: .scope)
        fetched_at = try c.decodeIfPresent(String.self, forKey: .fetched_at)
        updated_at = try c.decodeIfPresent(String.self, forKey: .updated_at)
    }
}

struct InnovationCreditItem: Codable, Identifiable, Equatable {
    var category: String?
    var required: String?
    var earned: String?
    var returned: String?

    var id: String { "\(category ?? "")|\(required ?? "")|\(earned ?? "")|\(returned ?? "")" }

    enum CodingKeys: String, CodingKey {
        case category, required, earned, returned
    }

    init(category: String? = nil, required: String? = nil, earned: String? = nil, returned: String? = nil) {
        self.category = category
        self.required = required
        self.earned = earned
        self.returned = returned
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        category = c.decodeFlexibleStringIfPresent(forKey: .category)
        required = c.decodeFlexibleStringIfPresent(forKey: .required)
        earned = c.decodeFlexibleStringIfPresent(forKey: .earned)
        returned = c.decodeFlexibleStringIfPresent(forKey: .returned)
    }

    static func displayCell(_ value: String?) -> String {
        guard let trimmed = value?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return "—"
        }
        return trimmed
    }
}

struct InnovationCreditsPayload: Codable, Equatable {
    var source: String?
    var items: [InnovationCreditItem]
    var fetched_at: String?
    var status: String?

    enum CodingKeys: String, CodingKey {
        case source, items, fetched_at, status
    }

    init(source: String? = "jw", items: [InnovationCreditItem] = [], fetched_at: String? = nil, status: String? = nil) {
        self.source = source
        self.items = items
        self.fetched_at = fetched_at
        self.status = status
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        source = try c.decodeIfPresent(String.self, forKey: .source)
        items = try c.decodeIfPresent([InnovationCreditItem].self, forKey: .items) ?? []
        fetched_at = try c.decodeIfPresent(String.self, forKey: .fetched_at)
        status = try c.decodeIfPresent(String.self, forKey: .status)
    }
}

struct OnlineNextItem: Codable, Equatable {
    var chapter_no: Int?
    var chapter_title: String?
    var section_no: String?
    var section_title: String?
    var kind: String
    var title: String
    var status: String?
    var url: String?
}

struct OnlineChapterItem: Codable, Identifiable, Equatable {
    var kind: String
    var title: String
    var status: String?
    var url: String?
    var section_no: String?
    var section_title: String?

    var id: String { "\(kind)|\(section_no ?? "")|\(title)|\(url ?? "")" }
}

struct OnlineChapter: Codable, Identifiable, Equatable {
    var no: Int
    var title: String
    var items: [OnlineChapterItem]

    var id: Int { no }

    enum CodingKeys: String, CodingKey {
        case no, title, items
    }

    init(no: Int, title: String, items: [OnlineChapterItem] = []) {
        self.no = no
        self.title = title
        self.items = items
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        no = try c.decodeIfPresent(Int.self, forKey: .no) ?? 0
        title = try c.decodeIfPresent(String.self, forKey: .title) ?? ""
        items = try c.decodeIfPresent([OnlineChapterItem].self, forKey: .items) ?? []
    }
}

struct OnlineCourse: Codable, Identifiable, Equatable {
    var source: String
    var course_id: String
    var name: String
    var open_url: String?
    var chapter_count: Int?
    var items_total: Int
    var items_done: Int
    var next: OnlineNextItem?
    var chapters: [OnlineChapter]?

    var id: String { "\(source):\(course_id)" }

    var completed: Bool { items_total > 0 && items_done >= items_total && next == nil }

    var progressRatio: Double {
        guard items_total > 0 else { return 0 }
        return min(1, max(0, Double(items_done) / Double(items_total)))
    }

    var progressPercent: Int {
        Int((progressRatio * 100).rounded())
    }
}

struct OnlineCoursesPayload: Codable, Equatable {
    var courses: [OnlineCourse]
    var generated_at: String?

    enum CodingKeys: String, CodingKey {
        case courses, generated_at
    }

    init(courses: [OnlineCourse] = [], generated_at: String? = nil) {
        self.courses = courses
        self.generated_at = generated_at
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        courses = try c.decodeIfPresent([OnlineCourse].self, forKey: .courses) ?? []
        generated_at = try c.decodeIfPresent(String.self, forKey: .generated_at)
    }
}

struct CachedOverview: Codable {
    var overview: OverviewResponse
    var cachedAt: String
}

final class OverviewCache {
    let url: URL

    init(url: URL) {
        self.url = url
    }

    static func defaultCache() -> OverviewCache? {
        guard let dir = try? FileManager.default.url(
            for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true
        ) else { return nil }
        return OverviewCache(url: dir.appendingPathComponent("overview_cache.json"))
    }

    func load() -> CachedOverview? {
        guard let data = try? Data(contentsOf: url) else { return nil }
        return try? JSONDecoder().decode(CachedOverview.self, from: data)
    }

    func save(_ cached: CachedOverview) throws {
        try FileManager.default.createDirectory(
            at: url.deletingLastPathComponent(), withIntermediateDirectories: true
        )
        let data = try JSONEncoder().encode(cached)
        try data.write(to: url, options: .atomic)
    }
}

// MARK: - Term & Weekly Schedule Logic

struct ResolvedTerm: Equatable {
    static let defaultTimes = [
        "08:00", "08:55", "09:55", "10:50", "11:45", "13:30",
        "14:25", "15:20", "16:15", "18:30", "19:25", "20:20"
    ]
    static let defaultDuration = 45

    var startMonday: Date
    var weeks: Int?
    var times: [String]
    var duration: Int
}

enum ScheduleBlockKind: String, Equatable {
    case course
    case schedule
    case exam
}

struct ScheduleBlock: Identifiable, Equatable {
    var id: String
    var kind: ScheduleBlockKind
    var dayIndex: Int // 1 = Monday ... 7 = Sunday
    var startMinutes: Int
    var endMinutes: Int
    var title: String
    var subtitle: String?
    var note: String?
    var timeLabel: String
    var courseRow: TimetableRow?
    var scheduleEvent: ScheduleEvent?
    var exam: OverviewExam?
}

enum TermScheduleLogic {
    static let beijingTimeZone = TimeZone(secondsFromGMT: 8 * 3600)!

    static var calendar: Calendar {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = beijingTimeZone
        cal.firstWeekday = 2 // Monday
        return cal
    }

    static func dateOnlyFormatter() -> DateFormatter {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.timeZone = beijingTimeZone
        f.dateFormat = "yyyy-MM-dd"
        return f
    }

    static func parseDateOnly(_ iso: String?) -> Date? {
        guard let iso else { return nil }
        let trimmed = iso.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.range(of: #"^\d{4}-\d{2}-\d{2}$"#, options: .regularExpression) != nil else { return nil }
        return dateOnlyFormatter().date(from: trimmed)
    }

    static func mondayOf(_ date: Date) -> Date {
        let cal = calendar
        let comps = cal.dateComponents([.year, .month, .day, .weekday], from: date)
        let midnight = cal.date(from: DateComponents(year: comps.year, month: comps.month, day: comps.day)) ?? date
        // Calendar weekday: 1 = Sunday, 2 = Monday ... 7 = Saturday -> offset Mon=0..Sun=6
        let weekday = comps.weekday ?? 2
        let offset = (weekday + 5) % 7
        return cal.date(byAdding: .day, value: -offset, to: midnight) ?? midnight
    }

    static func defaultTermStart(reference: Date = Date()) -> Date {
        let cal = calendar
        let comps = cal.dateComponents([.year, .month], from: reference)
        let year = comps.year ?? 2026
        let month = (comps.month ?? 1) >= 9 ? 9 : 3
        let firstOfMonth = cal.date(from: DateComponents(year: year, month: month, day: 1)) ?? reference
        var candidate = firstMondayOnOrAfter(firstOfMonth)
        if candidate > reference {
            let earlier = cal.date(byAdding: .month, value: -6, to: firstOfMonth) ?? firstOfMonth
            candidate = firstMondayOnOrAfter(earlier)
        }
        return candidate
    }

    private static func firstMondayOnOrAfter(_ date: Date) -> Date {
        let cal = calendar
        let weekday = cal.component(.weekday, from: date) // 1=Sun, 2=Mon
        let delta = (9 - weekday) % 7
        return cal.date(byAdding: .day, value: delta, to: date) ?? date
    }

    static func resolveTerm(_ payload: TermPayload?, reference: Date = Date()) -> ResolvedTerm {
        let times = validTimes(payload?.times) ?? ResolvedTerm.defaultTimes
        let duration: Int = {
            if let d = payload?.duration, (1...180).contains(d) { return d }
            return ResolvedTerm.defaultDuration
        }()
        let rawStart: String?
        let weeks: Int?
        if payload?.manual == true {
            rawStart = payload?.start
            weeks = payload?.weeks ?? payload?.calendar?.weeks
        } else {
            rawStart = payload?.calendar?.start ?? payload?.start
            weeks = payload?.calendar?.weeks ?? payload?.weeks
        }
        let startMonday = parseDateOnly(rawStart).map(mondayOf) ?? defaultTermStart(reference: reference)
        return ResolvedTerm(startMonday: startMonday, weeks: weeks, times: times, duration: duration)
    }

    private static func validTimes(_ times: [String]?) -> [String]? {
        guard let times, !times.isEmpty else { return nil }
        guard times.allSatisfy({ parseMinutes($0) != nil }) else { return nil }
        return times
    }

    static func parseMinutes(_ hhmm: String) -> Int? {
        let trimmed = hhmm.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.range(of: #"^([01]\d|2[0-3]):[0-5]\d$"#, options: .regularExpression) != nil else {
            return nil
        }
        let parts = trimmed.split(separator: ":")
        guard parts.count == 2, let h = Int(parts[0]), let m = Int(parts[1]) else { return nil }
        return h * 60 + m
    }

    static func formatMinutes(_ total: Int) -> String {
        let clamped = max(0, min(24 * 60, total))
        return String(format: "%02d:%02d", clamped / 60, clamped % 60)
    }

    static func currentWeek(for date: Date = Date(), term: ResolvedTerm) -> Int {
        let cal = calendar
        let targetMonday = mondayOf(date)
        let days = cal.dateComponents([.day], from: term.startMonday, to: targetMonday).day ?? 0
        return 1 + (days / 7)
    }

    static func weekDates(week: Int, term: ResolvedTerm) -> [Date] {
        let cal = calendar
        let base = cal.date(byAdding: .day, value: (week - 1) * 7, to: term.startMonday) ?? term.startMonday
        return (0..<7).compactMap { cal.date(byAdding: .day, value: $0, to: base) }
    }

    static func periodTimeRange(start: Int, end: Int, term: ResolvedTerm) -> (startMinutes: Int, endMinutes: Int, text: String)? {
        guard start >= 1, end >= start, end <= term.times.count,
              let sMin = parseMinutes(term.times[start - 1]),
              let eStart = parseMinutes(term.times[end - 1]) else { return nil }
        let eMin = min(1440, eStart + term.duration)
        let periodPart = start == end ? "第\(start)节" : "第\(start)–\(end)节"
        return (sMin, eMin, "\(periodPart) \(formatMinutes(sMin))–\(formatMinutes(eMin))")
    }

    static func parseWeeks(_ raw: String) -> [Int] {
        let cleaned = raw.replacingOccurrences(of: " ", with: "")
            .replacingOccurrences(of: "，", with: ",")
            .replacingOccurrences(of: "、", with: ",")
            .replacingOccurrences(of: ";", with: ",")
            .replacingOccurrences(of: "；", with: ",")
        var set = Set<Int>()
        for part in cleaned.split(separator: ",").map(String.init) {
            if part == "每周" {
                set.formUnion(1...53)
                continue
            }
            if part == "单周" {
                set.formUnion((1...53).filter { $0 % 2 == 1 })
                continue
            }
            if part == "双周" {
                set.formUnion((1...53).filter { $0 % 2 == 0 })
                continue
            }
            let isOdd = part.contains("单")
            let isEven = part.contains("双")
            let nums = part.captures(#"(\d{1,2})"#).compactMap { Int($0[1]) }
            guard let first = nums.first else { continue }
            let last = nums.count >= 2 ? nums[1] : first
            guard first >= 1, last >= first, last <= 53 else { continue }
            for w in first...last {
                if isOdd && w % 2 == 0 { continue }
                if isEven && w % 2 == 1 { continue }
                set.insert(w)
            }
        }
        return set.sorted()
    }

    // Prefer the selected week, then this week, then the first teaching week in the imported PDF.
    static func weekAfterImport(_ rows: [TimetableRow], selected: Int, current: Int) -> Int {
        var weeks = Set<Int>()
        for row in rows {
            weeks.formUnion(row.week_numbers ?? parseWeeks(row.weeks))
            for alt in row.alternates ?? [] {
                weeks.formUnion(alt.week_numbers ?? parseWeeks(alt.weeks ?? ""))
            }
        }
        if weeks.contains(selected) { return selected }
        if weeks.contains(current) { return current }
        return weeks.filter { (1...53).contains($0) }.min() ?? current
    }

    // The grid gives short events a minimum tap target. Keep that padding out of the time labels.
    static func dayColumns(_ blocks: [ScheduleBlock], minimumMinutes: Int) -> [[ScheduleBlock]] {
        var columns: [[ScheduleBlock]] = []
        for block in blocks.sorted(by: { $0.startMinutes < $1.startMinutes }) {
            if let index = columns.firstIndex(where: { column in
                guard let last = column.last else { return true }
                return max(last.endMinutes, last.startMinutes + minimumMinutes) <= block.startMinutes
            }) {
                columns[index].append(block)
            } else {
                columns.append([block])
            }
        }
        return columns
    }

    static func blocks(
        forWeek week: Int,
        term: ResolvedTerm,
        timetable: [TimetableRow],
        schedule: [ScheduleEvent],
        exams: [OverviewExam]
    ) -> [ScheduleBlock] {
        var result: [ScheduleBlock] = []
        let dates = weekDates(week: week, term: term)
        guard dates.count == 7 else { return result }
        let cal = calendar
        let weekStart = dates[0]
        let weekEnd = cal.date(byAdding: .day, value: 7, to: weekStart) ?? weekStart

        // 1. Timetable courses
        for row in timetable {
            guard (1...7).contains(row.day),
                  let range = periodTimeRange(start: row.start, end: row.end, term: term) else { continue }
            let primaryWeeks = row.week_numbers ?? parseWeeks(row.weeks)
            var displayRow = row
            var matched = primaryWeeks.contains(week)

            if !matched, let alternates = row.alternates {
                for alt in alternates {
                    let altWeeks = alt.week_numbers ?? alt.weeks.map(parseWeeks) ?? []
                    if altWeeks.contains(week) {
                        matched = true
                        displayRow.weeks = alt.weeks ?? altWeeks.map { String($0) }.joined(separator: "、")
                        displayRow.week_numbers = altWeeks
                        displayRow.teacher = alt.teacher
                        displayRow.note = alt.note
                        break
                    }
                }
            }
            guard matched else { continue }
            let subtitleParts = [row.room, displayRow.teacher].compactMap { value -> String? in
                guard let v = value?.trimmingCharacters(in: .whitespacesAndNewlines), !v.isEmpty else { return nil }
                return v
            }
            let cleanNote = displayRow.note?.trimmingCharacters(in: .whitespacesAndNewlines)
            displayRow.note = cleanNote?.isEmpty == true ? nil : cleanNote
            result.append(ScheduleBlock(
                id: "course-\(row.id)-w\(week)",
                kind: .course,
                dayIndex: row.day,
                startMinutes: range.startMinutes,
                endMinutes: range.endMinutes,
                title: row.name,
                subtitle: subtitleParts.isEmpty ? nil : subtitleParts.joined(separator: " · "),
                note: cleanNote?.isEmpty == true ? nil : cleanNote,
                timeLabel: range.text,
                courseRow: displayRow,
                scheduleEvent: nil,
                exam: nil
            ))
        }

        // 2. Schedule events
        for event in schedule {
            guard let startStr = TaskRules.due(event.start_at),
                  let endStr = TaskRules.due(event.end_at),
                  let startDate = TaskRules.formatter().date(from: startStr),
                  let endDate = TaskRules.formatter().date(from: endStr),
                  endDate > startDate,
                  endDate > weekStart,
                  startDate < weekEnd else { continue }
            let cleanLoc = event.location?.trimmingCharacters(in: .whitespacesAndNewlines)
            let cleanNote = event.note?.trimmingCharacters(in: .whitespacesAndNewlines)
            for idx in 0..<7 {
                let dayStart = dates[idx]
                let dayEnd = cal.date(byAdding: .day, value: 1, to: dayStart) ?? dayStart
                guard endDate > dayStart && startDate < dayEnd else { continue }
                let segStart = max(startDate, dayStart)
                let segEnd = min(endDate, dayEnd)
                let sMin = Int(segStart.timeIntervalSince(dayStart) / 60)
                let eMin = Int(segEnd.timeIntervalSince(dayStart) / 60)
                result.append(ScheduleBlock(
                    id: "schedule-\(event.id)-d\(idx + 1)",
                    kind: .schedule,
                    dayIndex: idx + 1,
                    startMinutes: sMin,
                    endMinutes: min(1440, eMin),
                    title: event.title,
                    subtitle: cleanLoc?.isEmpty == true ? nil : cleanLoc,
                    note: cleanNote?.isEmpty == true ? nil : cleanNote,
                    timeLabel: "\(formatMinutes(sMin))–\(formatMinutes(min(1440, eMin)))",
                    courseRow: nil,
                    scheduleEvent: event,
                    exam: nil
                ))
            }
        }

        // 3. Exams (end = due_at if later than start_at, else start_at + 120 minutes)
        for exam in exams {
            guard let startStr = TaskRules.due(exam.start_at),
                  let startDate = TaskRules.formatter().date(from: startStr) else { continue }
            let dueDate = TaskRules.due(exam.due_at).flatMap { TaskRules.formatter().date(from: $0) }
            let endDate: Date
            if let dueDate, dueDate > startDate {
                endDate = dueDate
            } else {
                endDate = startDate.addingTimeInterval(120 * 60)
            }
            guard endDate > weekStart && startDate < weekEnd else { continue }
            for idx in 0..<7 {
                let dayStart = dates[idx]
                let dayEnd = cal.date(byAdding: .day, value: 1, to: dayStart) ?? dayStart
                guard endDate > dayStart && startDate < dayEnd else { continue }
                let segStart = max(startDate, dayStart)
                let segEnd = min(endDate, dayEnd)
                let sMin = Int(segStart.timeIntervalSince(dayStart) / 60)
                let eMin = Int(segEnd.timeIntervalSince(dayStart) / 60)
                result.append(ScheduleBlock(
                    id: "exam-\(exam.id)-d\(idx + 1)",
                    kind: .exam,
                    dayIndex: idx + 1,
                    startMinutes: sMin,
                    endMinutes: min(1440, eMin),
                    title: exam.title,
                    subtitle: exam.course,
                    note: nil,
                    timeLabel: "考试 \(formatMinutes(sMin))–\(formatMinutes(min(1440, eMin)))",
                    courseRow: nil,
                    scheduleEvent: nil,
                    exam: exam
                ))
            }
        }

        return result.sorted {
            ($0.dayIndex, $0.startMinutes, $0.endMinutes, $0.title)
                < ($1.dayIndex, $1.startMinutes, $1.endMinutes, $1.title)
        }
    }
}
