import Foundation

enum PCClientError: LocalizedError, Equatable {
    case missingAddress
    case invalidAddress
    case outdatedServer
    case unauthorized
    case serverError(Int, String?)
    case timeout
    case network
    case invalidResponse
    case pdfTooLarge
    case unreadablePDF
    case writeInProgress

    var errorDescription: String? {
        switch self {
        case .missingAddress:
            return "请先在设置 → 连接电脑填写电脑地址"
        case .invalidAddress:
            return "电脑地址格式无效，请填写如 http://192.168.1.8:8789"
        case .outdatedServer:
            return "电脑端版本太旧，请更新电脑端"
        case .unauthorized:
            return "连接验证失败，请检查设置中的同步令牌"
        case let .serverError(status, detail):
            if let detail, !detail.isEmpty { return detail }
            return "电脑服务返回错误（HTTP \(status)）"
        case .timeout:
            return "连接电脑超时，请检查网络后重试"
        case .network:
            return "连不上电脑，请检查同一 Wi-Fi / Tailscale"
        case .invalidResponse:
            return "电脑返回的数据格式无效"
        case .pdfTooLarge:
            return "文件过大，请选择不超过 10 MB 的 PDF"
        case .unreadablePDF:
            return "无法读取 PDF，请确认文件已下载后重新选择"
        case .writeInProgress:
            return "正在保存其他更改，请稍后重试"
        }
    }
}

enum PCClient {
    static let maxPDFBytes = 10 * 1024 * 1024

    static func rootURL(from address: String) throws -> URL {
        let raw = address.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !raw.isEmpty else { throw PCClientError.missingAddress }
        guard let components = URLComponents(string: raw.contains("://") ? raw : "http://" + raw),
              let scheme = components.scheme?.lowercased(), ["http", "https"].contains(scheme),
              let host = components.host, !host.isEmpty,
              components.user == nil, components.password == nil,
              components.query == nil, components.fragment == nil,
              ["", "/"].contains(components.path),
              let url = components.url else {
            throw PCClientError.invalidAddress
        }
        return url
    }

    static func webURL(from address: String) -> URL? {
        guard let root = try? rootURL(from: address) else { return nil }
        return root.appendingPathComponent("web", isDirectory: true)
    }

    static func applyToken(_ token: String, to request: inout URLRequest) {
        let secret = token.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !secret.isEmpty else { return }
        request.setValue(secret, forHTTPHeaderField: "X-Study-Inbox-Agent-Token")
        request.setValue("Bearer " + secret, forHTTPHeaderField: "Authorization")
    }

    static func fetchOverview(address: String, token: String) async throws -> OverviewResponse {
        let root = try rootURL(from: address)
        var request = URLRequest(url: root.appendingPathComponent("api/device/overview"), timeoutInterval: 10)
        request.httpMethod = "GET"
        applyToken(token, to: &request)

        let (data, http) = try await perform(request, token: token)
        if http.statusCode == 404 {
            throw PCClientError.outdatedServer
        }
        try validateStatus(http, data: data, token: token)
        do {
            let decoded = try JSONDecoder().decode(OverviewResponse.self, from: data)
            guard decoded.ok else { throw PCClientError.invalidResponse }
            return decoded
        } catch let error as PCClientError {
            throw error
        } catch {
            throw PCClientError.invalidResponse
        }
    }

    static func timetableImportRequest(data: Data, filename: String, address: String, token: String) throws -> URLRequest {
        let root = try rootURL(from: address)
        guard data.count <= maxPDFBytes else { throw PCClientError.pdfTooLarge }
        guard !data.isEmpty, filename.lowercased().hasSuffix(".pdf") else { throw PCClientError.unreadablePDF }
        // Preserve UTF-8 names, escaping only quoted-string delimiters and control characters.
        let name = filename.components(separatedBy: .controlCharacters).joined(separator: "_")
            .replacingOccurrences(of: "\\", with: "\\\\")
            .replacingOccurrences(of: "\"", with: "\\\"")
        let boundary = "StudyInbox-" + UUID().uuidString
        var body = Data("--\(boundary)\r\n".utf8)
        body.append(Data("Content-Disposition: form-data; name=\"file\"; filename=\"\(name)\"\r\n".utf8))
        body.append(Data("Content-Type: application/pdf\r\n\r\n".utf8))
        body.append(data)
        body.append(Data("\r\n--\(boundary)--\r\n".utf8))

        var request = URLRequest(url: root.appendingPathComponent("api/timetable/import"), timeoutInterval: 60)
        request.httpMethod = "POST"
        request.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        applyToken(token, to: &request)
        request.httpBody = body
        return request
    }

    static func timetableImportCount(_ http: HTTPURLResponse, data: Data, token: String) throws -> Int {
        if http.statusCode == 404 {
            let detail = extractErrorDetail(from: data, secret: token)
            if let detail, detail.lowercased() != "not found" {
                throw PCClientError.serverError(404, detail)
            }
            throw PCClientError.outdatedServer
        }
        try validateStatus(http, data: data, token: token)
        struct ImportResult: Decodable { let count: Int }
        guard http.statusCode == 200, let result = try? JSONDecoder().decode(ImportResult.self, from: data),
              result.count >= 0 else { throw PCClientError.invalidResponse }
        return result.count
    }

    static func importTimetablePDF(data: Data, filename: String, address: String, token: String) async throws -> Int {
        let request = try timetableImportRequest(data: data, filename: filename, address: address, token: token)
        let (response, http) = try await perform(request, token: token)
        return try timetableImportCount(http, data: response, token: token)
    }

    static func setGradeIgnored(course: String, ignored: Bool, address: String, token: String) async throws {
        let root = try rootURL(from: address)
        var request: URLRequest
        if ignored {
            request = URLRequest(url: root.appendingPathComponent("api/ignore"), timeoutInterval: 10)
            request.httpMethod = "POST"
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            let body: [String: String] = ["kind": "score", "source": "jw", "course": course]
            request.httpBody = try JSONEncoder().encode(body)
        } else {
            guard var comps = URLComponents(url: root.appendingPathComponent("api/ignore"), resolvingAgainstBaseURL: false) else {
                throw PCClientError.invalidAddress
            }
            comps.queryItems = [
                URLQueryItem(name: "kind", value: "score"),
                URLQueryItem(name: "source", value: "jw"),
                URLQueryItem(name: "course", value: course)
            ]
            guard let url = comps.url else { throw PCClientError.invalidAddress }
            request = URLRequest(url: url, timeoutInterval: 10)
            request.httpMethod = "DELETE"
        }
        applyToken(token, to: &request)
        let (data, http) = try await perform(request, token: token)
        try validateStatus(http, data: data, token: token)
    }

    static func createSchedule(_ input: ScheduleWriteInput, address: String, token: String) async throws -> ScheduleEvent {
        let root = try rootURL(from: address)
        var request = URLRequest(url: root.appendingPathComponent("api/schedule"), timeoutInterval: 10)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(input)
        applyToken(token, to: &request)

        let (data, http) = try await perform(request, token: token)
        try validateStatus(http, data: data, token: token)
        guard let event = try? JSONDecoder().decode(ScheduleEvent.self, from: data) else {
            throw PCClientError.invalidResponse
        }
        return event
    }

    static func updateSchedule(id: Int, _ input: ScheduleWriteInput, address: String, token: String) async throws -> ScheduleEvent {
        let root = try rootURL(from: address)
        var request = URLRequest(url: root.appendingPathComponent("api/schedule/\(id)"), timeoutInterval: 10)
        request.httpMethod = "PATCH"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(input)
        applyToken(token, to: &request)

        let (data, http) = try await perform(request, token: token)
        try validateStatus(http, data: data, token: token)
        guard let event = try? JSONDecoder().decode(ScheduleEvent.self, from: data) else {
            throw PCClientError.invalidResponse
        }
        return event
    }

    static func deleteSchedule(id: Int, address: String, token: String) async throws {
        let root = try rootURL(from: address)
        var request = URLRequest(url: root.appendingPathComponent("api/schedule/\(id)"), timeoutInterval: 10)
        request.httpMethod = "DELETE"
        applyToken(token, to: &request)

        let (data, http) = try await perform(request, token: token)
        try validateStatus(http, data: data, token: token)
    }

    static func exportScheduleICS(address: String, token: String) async throws -> Data {
        let root = try rootURL(from: address)
        var request = URLRequest(url: root.appendingPathComponent("api/export/schedule.ics"), timeoutInterval: 15)
        request.httpMethod = "GET"
        applyToken(token, to: &request)

        let (data, http) = try await perform(request, token: token)
        try validateStatus(http, data: data, token: token)
        guard !data.isEmpty else { throw PCClientError.invalidResponse }
        return data
    }

    private static func perform(_ request: URLRequest, token: String) async throws -> (Data, HTTPURLResponse) {
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = request.timeoutInterval
        config.timeoutIntervalForResource = max(request.timeoutInterval, 15)
        let session = URLSession(configuration: config, delegate: PCNoRedirect(), delegateQueue: nil)
        defer { session.finishTasksAndInvalidate() }
        do {
            let (data, response) = try await session.data(for: request)
            guard let http = response as? HTTPURLResponse else {
                throw PCClientError.invalidResponse
            }
            return (data, http)
        } catch let error as PCClientError {
            throw error
        } catch let error as URLError where error.code == .timedOut {
            throw PCClientError.timeout
        } catch {
            throw PCClientError.network
        }
    }

    static func validateStatus(_ http: HTTPURLResponse, data: Data, token: String) throws {
        switch http.statusCode {
        case 200..<300:
            return
        case 401, 403:
            throw PCClientError.unauthorized
        default:
            let detail = extractErrorDetail(from: data, secret: token)
            throw PCClientError.serverError(http.statusCode, detail)
        }
    }

    static func extractErrorDetail(from data: Data, secret: String) -> String? {
        guard let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
        let raw: String?
        if let str = object["detail"] as? String {
            raw = str
        } else if let dict = object["detail"] as? [String: Any], let msg = dict["message"] as? String {
            raw = msg
        } else {
            raw = nil
        }
        guard var text = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty else { return nil }
        let trimmedSecret = secret.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedSecret.isEmpty {
            text = text.replacingOccurrences(of: trimmedSecret, with: "[已隐藏]")
        }
        return text
    }
}

private final class PCNoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest,
        completionHandler: @escaping (URLRequest?) -> Void
    ) {
        completionHandler(nil)
    }
}
