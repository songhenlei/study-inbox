import Foundation
import XCTest
@testable import StudyInbox

final class StudyInboxTests: XCTestCase {
    private let now = "2026-12-17T09:00:00"

    func testPythonIdentity() {
        XCTAssertEqual(TaskIdentity.make("yiban", "hw:1", "作业", nil, "homework"), "yiban:hw:1")
        XCTAssertEqual(TaskIdentity.make("yiban", nil, "作业", "高数", "homework"), "01885a139c4f")
        XCTAssertEqual(TaskIdentity.make("chaoxing", "", "练习", nil, "homework"), "e62c99a6d2f7")
    }

    func testMergeAndPruning() throws {
        var previous = StudyTask("chaoxing", "1", "homework", "第一章实验", status: "done", now: now)
        previous.confirmed_at = now
        let incoming = StudyTask("chaoxing", "1", "homework", "第一章实验", status: "todo", now: now)
        XCTAssertEqual(TaskRules.merge(previous, incoming, now: now).confirmed_at, now)
        XCTAssertEqual(TaskRules.merge(previous, incoming, now: now).status, "done")
        XCTAssertTrue(TaskRules.quiz(StudyTask("chaoxing", "2", "homework", "章节练习")))
        XCTAssertFalse(TaskRules.quiz(StudyTask("chaoxing", "3", "homework", "测验实验报告")))
        let date = try XCTUnwrap(TaskRules.formatter().date(from: now))
        XCTAssertTrue(TaskRules.prune(previous, now: date))
        var oldExam = StudyTask("jw", "1", "exam", "期末")
        oldExam.start_at = "2026-12-01T09:00:00"
        XCTAssertTrue(TaskRules.prune(oldExam, now: date))
        XCTAssertEqual(TaskRules.due("2026-12-17T01:00:00Z"), now)
    }

    func testYibanHomeworkAndExam() {
        let homework = #"<li><p class="hw-title">实践作业</p><p class="flow">截止时间：2026.12.20 23:59</p><a href="/group/9/homework/42/detail">打开</a></li>"#
        let exams = #"<li data-exam-id="7"><p title="期末"></p><span class="status">【进行中】</span><p class="bgc">2026.12.20 08:00 - 2026.12.20 10:00</p></li>"#
        let tasks = YibanParser.tasks("9", "高数", homework, exams, details: [
            "https://www.yooc.me/group/9/homework/42/detail": #"<input class="submit-hw" value="重新提交">"#
        ], now: now)
        XCTAssertEqual(tasks.map(\.id), ["yiban:hw:9:42", "yiban:exam:9:7"])
        XCTAssertEqual(tasks.first?.due_at, "2026-12-20T23:59:00")
        XCTAssertEqual(tasks.first?.status, "done")
        XCTAssertEqual(tasks.last?.status, "todo")
    }

    func testYuketangTasks() {
        let rooms = YuketangParser.classrooms(#"{"data":{"list":[{"classroom_id":"12","course":{"name":"英语"}}]}}"#)
        XCTAssertEqual(rooms?.first?.1, "英语")
        let tasks = YuketangParser.activities("12", "英语",
            todos: [["name": "第二章作业", "type": 6, "leaf_id": "88"]],
            logs: [["title": "函数练习", "type": 6, "id": "9", "is_finished": false]], now: now)
        XCTAssertEqual(tasks.map(\.id), ["yuketang:todo:12:88"])
        XCTAssertEqual(tasks.first?.type, "homework")
    }

    func testJwExamAndGrade() {
        let rows = [["kcmc": "大学物理", "ksmc": "期末", "kssj": "2027-01-12(08:30-10:30)", "sjbh": "abc"]]
        let tasks = JwParser.exams(rows, scores: [["kcmc": "大学物理", "cj": "90"]], now: now)
        XCTAssertEqual(tasks.first?.id, "jw:exam:a9993e364706")
        XCTAssertEqual(tasks.first?.start_at, "2027-01-12T08:30:00")
        XCTAssertEqual(tasks.first?.status, "done")
    }

    func testMoocExam() {
        let tasks = MoocParser.exams("TEST-7", "慕课", "3",
                                    #"{"code":0,"result":[{"id":4,"name":"期末考试","finished":false,"endTime":1767225540000}]}"#, now: now)
        XCTAssertEqual(tasks.first?.id, "mooc:exam:TEST-7:4")
        XCTAssertEqual(tasks.first?.status, "todo")
        XCTAssertEqual(tasks.first?.url_kind, "notice")
    }

    func testChaoxingEncAndHomework() {
        let c = ChaoxingCourse(name: "高数", id: "cid", classID: "clz", cpi: "cpi1")
        let fields = #"<input id="enc" value="E1"><input id="workEnc" value="W1"><input id="examEnc" value="X1">"#
        XCTAssertTrue(ChaoxingParser.list(c, html: fields, url: "", exams: false)?.contains("enc=W1") == true)
        XCTAssertNil(ChaoxingParser.list(c, html: "", url: "", exams: false))
        let tasks = ChaoxingParser.tasks(#"<li data="/mooc2/work/view?workId=99"><p class="overHidden2">第二章作业</p><p class="status">未交</p>剩余 1 天</li>"#,
                                         c, exams: false, now: now)
        XCTAssertEqual(tasks.first?.id, "chaoxing:cid:99")
        XCTAssertEqual(tasks.first?.due_at, "2026-12-18T09:00:00")
    }

    func testDevicePayloadAndMissingItems() throws {
        let task = StudyTask("yiban", "x", "homework", "测试", now: now)
        let op = DeviceOp(op: "status", id: task.id, status: "done")
        let payload = DeviceRequest(device_id: "ios-example", platform: "yiban", items: [task], ops: [op], client_time: now + "+08:00")
        let data = try JSONEncoder().encode(payload)
        let row = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? Row)
        XCTAssertEqual(row["device_id"] as? String, "ios-example")
        XCTAssertEqual(row["claim"] as? Bool, false)
        XCTAssertEqual((row["ops"] as? [Row])?.first?["status"] as? String, "done")
        XCTAssertThrowsError(try JSONDecoder().decode(DeviceResponse.self, from: Data(#"{"ok":true,"platform":"yiban","revision":1,"ignored":[],"deleted":[]}"#.utf8)))
    }

    func testSyncSnapshotSeparatesPlatformCompletionFromExplicitReopen() throws {
        let date = try XCTUnwrap(TaskRules.formatter().date(from: now))
        let done = StudyTask("chaoxing", "1", "homework", "第一章作业", status: "done", now: now)
        var todo = done
        todo.status = "todo"
        var state = TaskState()
        state.ingest([done], at: date)
        XCTAssertNil(state.tasks[done.id])
        XCTAssertEqual(state.syncSnapshot(platform: "chaoxing", fetched: [done]).first?.status, "done")

        state.accept(DeviceResponse(ok: true, platform: "chaoxing", revision: 1, items: [todo],
                                    ignored: [], deleted: [], status_overrides: [todo.id]), sent: [])
        state.ingest([done], at: date)
        XCTAssertEqual(state.tasks[todo.id]?.status, "todo")
        XCTAssertEqual(state.syncSnapshot(platform: "chaoxing", fetched: [done]).first?.status, "done")
    }

    func testLoginDetection() throws {
        let token = try XCTUnwrap(HTTPCookie(properties: [.domain: ".yiban.cn", .path: "/", .name: "yiban_user_token", .value: "synthetic"]))
        XCTAssertFalse(Platform.yiban.ready(at: URL(string: "https://www.yiban.cn/login/?t=1#form")!, cookies: [token]))
        XCTAssertTrue(Platform.yiban.ready(at: URL(string: "https://www.yiban.cn/")!, cookies: [token]))
        XCTAssertFalse(Platform.jw.ready(at: Platform.jw.login, cookies: []))
        XCTAssertTrue(Platform.jw.ready(at: URL(string: "https://jwglxt.zstu.edu.cn/jwglxt/xtgl/index_initMenu.html")!, cookies: []))
        XCTAssertFalse(Platform.jw.owns(host: "jwglxt.zstu.edu.cn.example.invalid"))
    }

    func testSQLiteRoundTripAndDeviceReplacement() throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let store = try TaskStore(url: directory.appendingPathComponent("tasks.db"))
        let task = StudyTask("yuketang", "x", "homework", "作业", now: now)
        let course = StudyTask("yuketang", "course:x", "course", "高数", now: now)
        var state = TaskState()
        state.ingest([task, course])
        state.edit(task, operation: DeviceOp(op: "ignore", id: task.id, status: nil))
        try store.save(state)
        state = try store.load()
        XCTAssertEqual(state.ignored[task.id], "yuketang")
        XCTAssertEqual(state.pending.count, 1)
        state.accept(DeviceResponse(ok: true, platform: "yuketang", revision: 2, items: [], ignored: [], deleted: [task.id]),
                     sent: Set(state.pending.map { $0.0 }))
        state.ingest([task])
        XCTAssertEqual(Set(state.tasks.keys), Set([course.id]))
        XCTAssertTrue(state.pending.isEmpty)
        XCTAssertEqual(state.meta["revision"], "2")
    }
}
