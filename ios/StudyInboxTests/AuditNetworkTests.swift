import Foundation
import XCTest
@testable import StudyInbox

private func pcReply(_ request: URLRequest, _ status: Int, _ body: String) throws -> (Data, HTTPURLResponse) {
    let url = try XCTUnwrap(request.url)
    let response = try XCTUnwrap(HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: nil))
    return (Data(body.utf8), response)
}

private actor RequestGate {
    nonisolated let paused = XCTestExpectation(description: "Mock request paused")
    private var blocked: CheckedContinuation<Void, Never>?
    private var released = false

    func pause() async {
        if released { return }
        guard blocked == nil else { return XCTFail("Unexpected second request") }
        await withCheckedContinuation { continuation in
            blocked = continuation
            paused.fulfill()
        }
    }

    func resume() {
        released = true
        blocked?.resume()
        blocked = nil
    }
}

final class AuditNetworkTests: XCTestCase {
    private let address = "https://pc.example.invalid"
    private let token = "synthetic-token"
    private let input = ScheduleWriteInput(title: "讨论", start_at: "2026-12-18T13:00:00",
                                           end_at: "2026-12-18T13:30:00", location: nil, note: nil)
    private let event = #"{"id":1,"title":"讨论","start_at":"2026-12-18T13:00:00","end_at":"2026-12-18T13:30:00"}"#

    func testAllPCWritesSendBothHeadersAndPreserveGradeName() async throws {
        var seen: [String] = []
        let transport: PCClient.Transport = { [token, event] request in
            XCTAssertEqual(request.value(forHTTPHeaderField: "X-Study-Inbox-Agent-Token"), token)
            XCTAssertEqual(request.value(forHTTPHeaderField: "Authorization"), "Bearer " + token)
            XCTAssertNil(request.value(forHTTPHeaderField: "Origin"))
            let url = try XCTUnwrap(request.url)
            let route = (request.httpMethod ?? "") + " " + url.path
            seen.append(route)
            switch route {
            case "DELETE /api/ignore":
                XCTAssertTrue(url.absoluteString.contains("course=C%2B%2B%20%26%20Swift"))
                return try pcReply(request, 200, #"{"removed":true}"#)
            case "POST /api/ignore":
                let json = try JSONDecoder().decode([String: String].self, from: XCTUnwrap(request.httpBody))
                XCTAssertEqual(json["course"], "C++ & Swift")
                return try pcReply(request, 200, #"{"ignored":1}"#)
            case "POST /api/timetable/import":
                return try pcReply(request, 200, #"{"count":2}"#)
            case "POST /api/device/sync":
                return try pcReply(request, 200, #"{"ok":true,"platform":"jw","revision":1,"items":[],"ignored":[],"deleted":[]}"#)
            case "DELETE /api/schedule/1":
                return try pcReply(request, 200, #"{"deleted":true}"#)
            default:
                return try pcReply(request, route.hasPrefix("POST") ? 201 : 200, event)
            }
        }
        for ignored in [true, false] {
            try await PCClient.setGradeIgnored(course: "C++ & Swift", ignored: ignored, address: address,
                                               token: token, transport: transport)
        }
        _ = try await PCClient.createSchedule(input, address: address, token: token, transport: transport)
        _ = try await PCClient.updateSchedule(id: 1, input, address: address, token: token, transport: transport)
        try await PCClient.deleteSchedule(id: 1, address: address, token: token, transport: transport)
        _ = try await PCClient.importTimetablePDF(data: Data("%PDF-1.4".utf8), filename: "课程.pdf",
                                                  address: address, token: token, transport: transport)
        let payload = DeviceRequest(device_id: "test", platform: "jw", items: [], ops: [])
        _ = try await DeviceSync.push(payload, address: address, token: " \(token) ", transport: transport)
        XCTAssertEqual(seen, ["POST /api/ignore", "DELETE /api/ignore", "POST /api/schedule", "PATCH /api/schedule/1",
                              "DELETE /api/schedule/1", "POST /api/timetable/import", "POST /api/device/sync"])
    }

    func testDeviceSyncStatusAndSafeDetails() async throws {
        XCTAssertNil(PCClient.extractErrorDetail(from: Data(#"{"detail":"Authorization: Bearer other"}"#.utf8), secret: token))
        let payload = DeviceRequest(device_id: "test", platform: "jw", items: [], ops: [])
        do {
            _ = try await DeviceSync.push(payload, address: address, token: "  ") { _ in
                XCTFail("Sent an unauthenticated snapshot")
                throw PCClientError.network
            }
            XCTFail("Missing token accepted")
        } catch let error as PCClientError {
            XCTAssertEqual(error, .unauthorized)
        }
        for status in [401, 403, 404, 409, 413, 422, 503] {
            do {
                _ = try await DeviceSync.push(payload, address: address, token: token) { request in
                    let body = status == 422 ? #"{"detail":[{"msg":"数据无效 synthetic-token","input":"secret"}]}"# : "{}"
                    return try pcReply(request, status, body)
                }
                XCTFail("Unexpected success \(status)")
            } catch let error as PCClientError {
                switch status {
                case 401, 403: XCTAssertEqual(error, .unauthorized)
                case 404: XCTAssertEqual(error, .outdatedServer)
                case 422: XCTAssertEqual(error, .serverError(422, "数据无效 [已隐藏]"))
                default:
                    XCTAssertEqual(error, .serverError(status, nil))
                    XCTAssertFalse(error.localizedDescription.contains("HTTP"))
                }
            }
        }
    }

    func testImportChecksPDFHeaderAndTotalMultipartBytes() {
        XCTAssertThrowsError(try PCClient.timetableImportRequest(data: Data("html".utf8), filename: "a.pdf",
                                                                 address: address, token: token)) {
            XCTAssertEqual($0 as? PCClientError, .unreadablePDF)
        }
        var data = Data("%PDF-".utf8)
        data.append(Data(repeating: 0, count: PCClient.maxPDFBytes - data.count))
        XCTAssertThrowsError(try PCClient.timetableImportRequest(data: data, filename: "课程.pdf",
                                                                 address: address, token: token)) {
            XCTAssertEqual($0 as? PCClientError, .pdfTooLarge)
        }
    }

    @MainActor
    func testImportSupersedesLateReadAndRejectsConcurrentWrites() async throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: dir) }
        let cache = OverviewCache(url: dir.appendingPathComponent("overview.json"))
        try cache.save(CachedOverview(overview: OverviewResponse(revision: 1), cachedAt: "old"))
        let pdf = dir.appendingPathComponent("study.pdf")
        try Data("%PDF-1.4".utf8).write(to: pdf)
        let oldRead = RequestGate()
        let upload = RequestGate()
        let model = OverviewModel(cache: cache) { request in
            if request.value(forHTTPHeaderField: "Authorization") == "Bearer old" {
                await oldRead.pause()
                return try pcReply(request, 200, #"{"ok":true,"revision":2}"#)
            }
            if request.httpMethod == "POST" {
                await upload.pause()
                return try pcReply(request, 200, #"{"count":1}"#)
            }
            return try pcReply(request, 200, #"{"ok":true,"revision":3}"#)
        }
        XCTAssertTrue(model.isOfflineCache)
        let initial = Task { [address] in await model.refresh(address: address, token: "old") }
        await fulfillment(of: [oldRead.paused], timeout: 5)
        let importing = Task { [address, token] in try await model.importTimetablePDF(from: pdf, address: address, token: token) }
        await fulfillment(of: [upload.paused], timeout: 5)
        guard model.writing else {
            await oldRead.resume()
            await upload.resume()
            _ = try await importing.value
            return XCTFail("Expected an in-flight import")
        }
        let busy = await model.createSchedule(input, address: address, token: token)
        XCTAssertEqual(busy, PCClientError.writeInProgress.errorDescription)
        do {
            _ = try await model.importTimetablePDF(from: pdf, address: address, token: token)
            XCTFail("Concurrent import accepted")
        } catch let error as PCClientError {
            XCTAssertEqual(error, .writeInProgress)
        }
        await upload.resume()
        let count = try await importing.value
        XCTAssertEqual(count, 1)
        await oldRead.resume()
        await initial.value
        XCTAssertEqual(model.overview?.revision, 3)
        XCTAssertEqual(cache.load()?.overview.revision, 3)
        XCTAssertFalse(model.isOffline || model.writing || model.loading)
    }

    @MainActor
    func testSavedScheduleWithFailedRefreshKeepsCacheAndWarns() async throws {
        let model = OverviewModel(cache: nil) { [event] request in
            if request.httpMethod == "POST" { return try pcReply(request, 201, event) }
            if request.value(forHTTPHeaderField: "Authorization") == "Bearer old" {
                return try pcReply(request, 200, #"{"ok":true,"revision":1}"#)
            }
            return try pcReply(request, 403, "{}")
        }
        await model.refresh(address: address, token: "old")
        let error = await model.createSchedule(input, address: address, token: token)
        XCTAssertNil(error)
        XCTAssertTrue(model.isOfflineCache)
        XCTAssertTrue(model.errorMessage?.contains("已新建日程") == true)
        XCTAssertTrue(model.errorMessage?.contains("同步令牌") == true)
        XCTAssertEqual(model.overview?.revision, 1)
    }

    func testExportRejectsHTMLSuccessPage() async throws {
        do {
            _ = try await PCClient.exportScheduleICS(address: address, token: token) { request in
                try pcReply(request, 200, "<html>Login</html>")
            }
            XCTFail("Accepted HTML")
        } catch let error as PCClientError {
            XCTAssertEqual(error, .invalidResponse)
        }
    }
}
