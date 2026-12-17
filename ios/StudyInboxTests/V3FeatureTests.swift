import Foundation
import XCTest
@testable import StudyInbox

final class V3FeatureTests: XCTestCase {
    private let address = "https://pc.example.invalid"
    private let token = "synthetic-token"

    func testTimetableImportMultipartRequest() throws {
        let pdf = Data([0x25, 0x50, 0x44, 0x46, 0x2D, 0x00, 0xFF, 0x0D, 0x0A])
        let request = try PCClient.timetableImportRequest(
            data: pdf, filename: "教务 日程表.pdf", address: address + "/", token: " \(token) "
        )
        XCTAssertEqual(request.url?.absoluteString, address + "/api/timetable/import")
        XCTAssertEqual(request.httpMethod, "POST")
        XCTAssertEqual(request.value(forHTTPHeaderField: "X-Study-Inbox-Agent-Token"), token)
        XCTAssertEqual(request.value(forHTTPHeaderField: "Authorization"), "Bearer " + token)
        let type = try XCTUnwrap(request.value(forHTTPHeaderField: "Content-Type"))
        let prefix = "multipart/form-data; boundary="
        XCTAssertTrue(type.hasPrefix(prefix))
        let boundary = String(type.dropFirst(prefix.count))
        XCTAssertFalse(boundary.isEmpty)

        var expected = Data("--\(boundary)\r\n".utf8)
        expected.append(Data("Content-Disposition: form-data; name=\"file\"; filename=\"教务 日程表.pdf\"\r\n".utf8))
        expected.append(Data("Content-Type: application/pdf\r\n\r\n".utf8))
        expected.append(pdf)
        expected.append(Data("\r\n--\(boundary)--\r\n".utf8))
        XCTAssertEqual(try XCTUnwrap(request.httpBody), expected)
    }

    func testTimetableImportFilenameAndSizeGuards() throws {
        let data = Data("%PDF-synthetic".utf8)
        let request = try PCClient.timetableImportRequest(
            data: data, filename: "成绩\"\r\nX-Test: bad.PDF", address: address, token: ""
        )
        let body = String(decoding: try XCTUnwrap(request.httpBody), as: UTF8.self)
        XCTAssertFalse(body.contains("\r\nX-Test:"))
        XCTAssertTrue(body.contains("成绩\\\""))
        XCTAssertNil(request.value(forHTTPHeaderField: "Authorization"))
        XCTAssertThrowsError(try PCClient.timetableImportRequest(
            data: data, filename: "a.pdf", address: "  ", token: token
        )) { XCTAssertEqual($0 as? PCClientError, .missingAddress) }
        XCTAssertThrowsError(try PCClient.timetableImportRequest(
            data: Data(repeating: 0, count: 10 * 1024 * 1024 + 1), filename: "big.pdf", address: address, token: token
        )) { XCTAssertEqual($0 as? PCClientError, .pdfTooLarge) }
        XCTAssertThrowsError(try PCClient.timetableImportRequest(
            data: data, filename: "bad.txt", address: address, token: token
        )) { XCTAssertEqual($0 as? PCClientError, .unreadablePDF) }
    }

    private func importCount(_ status: Int, _ json: String) throws -> Int {
        let url = try XCTUnwrap(URL(string: address + "/api/timetable/import"))
        let http = try XCTUnwrap(HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: nil))
        return try PCClient.timetableImportCount(http, data: Data(json.utf8), token: token)
    }

    func testTimetableImportCount() throws {
        XCTAssertEqual(try importCount(200, #"{"count":12}"#), 12)
        for body in ["{}", "not json", #"{"count":-1}"#, #"{"count":"12"}"#] {
            XCTAssertThrowsError(try importCount(200, body)) {
                XCTAssertEqual($0 as? PCClientError, .invalidResponse)
            }
        }
    }

    func testTimetableImportErrorMappingAndRedaction() {
        for status in [404, 413, 422, 503] {
            XCTAssertThrowsError(try importCount(status, #"{"detail":"导入失败 synthetic-token"}"#)) {
                XCTAssertEqual($0 as? PCClientError, .serverError(status, "导入失败 [已隐藏]"))
            }
        }
        XCTAssertThrowsError(try importCount(404, #"{"detail":"Not Found"}"#)) {
            XCTAssertEqual($0 as? PCClientError, .outdatedServer)
        }
        XCTAssertThrowsError(try importCount(422, #"{"detail":{"message":"未识别出课程"}}"#)) {
            XCTAssertEqual($0 as? PCClientError, .serverError(422, "未识别出课程"))
        }
        XCTAssertThrowsError(try importCount(403, "{}")) {
            XCTAssertEqual($0 as? PCClientError, .unauthorized)
        }
    }

    func testImportedWeekIncludesAlternateClasses() {
        let row = TimetableRow(day: 5, start: 1, end: 2, name: "高数", weeks: "2-5周",
                               alternates: [TimetableAlternate(weeks: "7周", teacher: nil, week_numbers: [7], note: nil)])
        XCTAssertEqual(TermScheduleLogic.weekAfterImport([row], selected: 7, current: 3), 7)
        XCTAssertEqual(TermScheduleLogic.weekAfterImport([row], selected: 8, current: 3), 3)
        XCTAssertEqual(TermScheduleLogic.weekAfterImport([row], selected: 8, current: 9), 2)
    }

    func testYuketangWebLoginNeedsSessionOrIndex() throws {
        let platform = Platform.yuketang
        XCTAssertEqual(platform.login.absoluteString, "https://www.yuketang.cn/web")
        XCTAssertFalse(platform.ready(at: platform.login, cookies: []))
        let index = try XCTUnwrap(URL(string: "https://www.yuketang.cn/v2/web/index?tab=student"))
        XCTAssertTrue(platform.ready(at: index, cookies: []))
        let cookie = try XCTUnwrap(HTTPCookie(properties: [
            .domain: ".yuketang.cn", .path: "/", .name: "sessionid", .value: "synthetic"
        ]))
        XCTAssertTrue(platform.ready(at: platform.login, cookies: [cookie]))
    }

    func testStudyFeedIncludesNoticesAndUsesBeijingWeekBoundary() throws {
        let now = try XCTUnwrap(TaskRules.formatter().date(from: "2026-12-17T10:00:00"))
        var state = TaskState()
        var notice = StudyTask("manual", "1", "notice", "通知")
        notice.due_at = "2026-12-24T23:59:59"
        var later = StudyTask("manual", "2", "homework", "远期作业")
        later.due_at = "2026-12-25T00:00:00"
        var expired = StudyTask("manual", "3", "homework", "过期")
        expired.due_at = "2026-12-17T09:59:59"
        let done = StudyTask("manual", "4", "homework", "已完成", status: "done")
        let hidden = StudyTask("manual", "5", "notice", "已忽略")
        for task in [notice, later, expired, done, hidden] { state.tasks[task.id] = task }
        state.ignored[hidden.id] = hidden.source
        let feed = StudyFeed(state: state, online: [], now: now)
        XCTAssertEqual(feed.homework.map(\.id), [notice.id, later.id, done.id])
        XCTAssertEqual(feed.homework.filter { $0.matches(.week, showDone: false) }.map(\.id), [notice.id])
        XCTAssertEqual(feed.homework.filter { $0.matches(.unfinished, showDone: true) }.count, 2)
        XCTAssertEqual(feed.homework.filter { $0.matches(.all, showDone: false) }.count, 2)
        XCTAssertEqual(feed.homework.filter { $0.matches(.all, showDone: true) }.count, 3)
        XCTAssertEqual(StudyFeed.ignored(state, now: now).map(\.id), [hidden.id])
    }

    func testStudyFeedExamLifecycleAndCourseDeduplication() throws {
        let now = try XCTUnwrap(TaskRules.formatter().date(from: "2026-12-17T10:00:00"))
        var state = TaskState()
        var ongoing = StudyTask("jw", "1", "exam", "正在进行")
        ongoing.start_at = "2026-12-17T09:00:00"
        var ended = StudyTask("jw", "2", "exam", "已结束")
        ended.due_at = "2026-12-17T10:00:00"
        let course = StudyTask("yuketang", "course:3", "course", "线性代数")
        for task in [ongoing, ended, course] { state.tasks[task.id] = task }
        let online = try JSONDecoder().decode(OnlineCourse.self, from: Data(#"""
        {"source":"yuketang","course_id":"3","name":"线性代数","items_total":2,"items_done":1}
        """#.utf8))
        let feed = StudyFeed(state: state, online: [online], now: now)
        XCTAssertEqual(feed.exams.filter(\.ongoing).map(\.id), [ongoing.id])
        XCTAssertEqual(feed.exams.filter(\.done).map(\.id), [ended.id])
        XCTAssertEqual(feed.exams.filter { $0.matches(.week, showDone: true) }.map(\.id), [ongoing.id])
        ongoing.due_at = "2026-12-17T11:00:00"
        let ranged = StudyItem(ongoing, now: now, formatter: TaskRules.formatter())
        XCTAssertEqual(ranged.timeLabel(now: now), "12.17 09:00–11:00")
        XCTAssertTrue(ranged.ongoing)
        XCTAssertEqual(feed.courses.count, 1)
        XCTAssertTrue(feed.localCourses.isEmpty)
        state.ignored[course.id] = course.source
        XCTAssertTrue(StudyFeed(state: state, online: [online], now: now).courses.isEmpty)
    }
}
