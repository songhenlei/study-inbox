import Foundation
import SQLite3
import XCTest
@testable import StudyInbox

final class AuditStateTests: XCTestCase {
    @MainActor
    func testUnreadableSnapshotDoesNotEnableDestructiveSave() async throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let url = directory.appendingPathComponent("tasks.db")
        let store = try TaskStore(url: url)
        var db: OpaquePointer?
        guard sqlite3_open(url.path, &db) == SQLITE_OK else { return XCTFail("Cannot open temporary SQLite") }
        defer { sqlite3_close(db) }
        let sql = "INSERT INTO tasks (id,value) VALUES ('broken','not-json')"
        XCTAssertEqual(sqlite3_exec(db, sql, nil, nil, nil), SQLITE_OK)
        XCTAssertThrowsError(try store.load())
        let inbox = InboxModel(databaseURL: url)
        XCTAssertFalse(inbox.message.isEmpty)
        inbox.edit(StudyTask("manual", nil, "notice", "测试"), "ignore")
        XCTAssertThrowsError(try store.load())
    }

    func testYuketangIgnoresExpiredForeignAndLookalikeSessions() throws {
        let platform = Platform.yuketang
        let expired = try XCTUnwrap(HTTPCookie(properties: [
            .name: "sessionid", .value: "synthetic", .domain: ".yuketang.cn", .path: "/", .expires: Date(timeIntervalSince1970: 1)
        ]))
        let foreign = try XCTUnwrap(HTTPCookie(properties: [
            .name: "sessionid", .value: "synthetic", .domain: "yuketang.cn.example.invalid", .path: "/"
        ]))
        XCTAssertFalse(platform.ready(at: platform.login, cookies: [expired, foreign]))
        let lookalike = try XCTUnwrap(URL(string: "https://www.yuketang.cn/v2/web/index-login"))
        XCTAssertFalse(platform.ready(at: lookalike, cookies: []))
        let index = try XCTUnwrap(URL(string: "https://www.yuketang.cn/v2/web/index/student"))
        XCTAssertTrue(platform.ready(at: index, cookies: []))
    }

    func testPendingReopenSurvivesPlatformRefreshAndLatePCReply() {
        var task = StudyTask("jw", "1", "exam", "旧标题", status: "done")
        var state = TaskState()
        state.tasks[task.id] = task
        state.edit(task, operation: DeviceOp(op: "status", id: task.id, status: "todo"))
        task.title = "新标题"
        state.ingest([task])
        XCTAssertEqual(state.tasks[task.id]?.title, "新标题")
        XCTAssertEqual(state.tasks[task.id]?.status, "todo")
        XCTAssertNil(state.tasks[task.id]?.confirmed_at)
        state.accept(DeviceResponse(ok: true, platform: "jw", revision: 1, items: [], ignored: [], deleted: []), sent: [])
        XCTAssertEqual(state.tasks[task.id]?.status, "todo")
        XCTAssertEqual(state.pending.count, 1)
        state.accept(DeviceResponse(ok: true, platform: "jw", revision: 2, items: [], ignored: [], deleted: [task.id]), sent: [])
        XCTAssertNil(state.tasks[task.id])
        XCTAssertEqual(state.deleted[task.id], "jw")
    }

    func testExamWithStartOnlyEndsAtBeijingMidnight() throws {
        let formatter = TaskRules.formatter()
        var task = StudyTask("jw", "1", "exam", "测试")
        task.start_at = "2026-12-18T08:00:00"
        task.due_at = task.start_at
        let midnight = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-18T16:00:00Z"))
        XCTAssertTrue(StudyItem(task, now: midnight.addingTimeInterval(-1), formatter: formatter).ongoing)
        let ended = StudyItem(task, now: midnight, formatter: formatter)
        XCTAssertTrue(ended.done)
        XCTAssertFalse(ended.matches(.week, showDone: true))
        XCTAssertTrue(ended.matches(.all, showDone: true))
    }

    func testShortOverlappingAndMidnightScheduleSegmentsKeepRealTimes() throws {
        let monday = try XCTUnwrap(TermScheduleLogic.parseDateOnly("2026-12-14"))
        let term = ResolvedTerm(startMonday: monday, weeks: 18, times: ResolvedTerm.defaultTimes, duration: 45)
        let event = ScheduleEvent(id: 1, title: "跨日", start_at: "2026-12-18T23:55:00", end_at: "2026-12-19T00:05:00")
        let exam = OverviewExam(id: "ex1", title: "口试", start_at: "2026-12-18T23:50:00", due_at: "2026-12-18T23:59:00")
        let blocks = TermScheduleLogic.blocks(forWeek: 1, term: term, timetable: [], schedule: [event], exams: [exam])
        XCTAssertEqual(blocks.map(\.timeLabel), ["考试 23:50–23:59", "23:55–24:00", "00:00–00:05"])
        let friday = blocks.filter { $0.dayIndex == 5 }
        XCTAssertEqual(TermScheduleLogic.dayColumns(friday, minimumMinutes: 48).count, 2)
        XCTAssertEqual(blocks.last?.dayIndex, 6)
        XCTAssertEqual(blocks.last?.endMinutes, 5)
    }

    func testAlternateCourseUsesItsOwnWeekTeacherAndNote() {
        let row = TimetableRow(day: 1, start: 1, end: 2, name: "数学", weeks: "1周", teacher: "甲", note: "第一周备注",
            alternates: [TimetableAlternate(weeks: "2周", teacher: "乙", week_numbers: [2], note: nil)])
        let blocks = TermScheduleLogic.blocks(forWeek: 2, term: TermScheduleLogic.resolveTerm(nil),
                                              timetable: [row], schedule: [], exams: [])
        XCTAssertEqual(blocks.first?.courseRow?.weeks, "2周")
        XCTAssertEqual(blocks.first?.courseRow?.teacher, "乙")
        XCTAssertNil(blocks.first?.courseRow?.note)
        XCTAssertNil(blocks.first?.note)
    }

    func testMissingNextItemDoesNotImplyOnlineCompletion() throws {
        let data = Data(#"{"source":"chaoxing","course_id":"1","name":"网课","items_total":10,"items_done":4}"#.utf8)
        var course = try JSONDecoder().decode(OnlineCourse.self, from: data)
        XCTAssertEqual(course.progressPercent, 40)
        XCTAssertFalse(course.completed)
        course.items_done = 10
        XCTAssertTrue(course.completed)
    }

    func testLargeNumericCourseCodeDoesNotOverflowInt() throws {
        let data = Data(#"{"day":1,"start":1,"end":2,"name":"数学","weeks":"1周","kch":1e24}"#.utf8)
        let row = try JSONDecoder().decode(TimetableRow.self, from: data)
        XCTAssertNotNil(row.kch)
    }
}
