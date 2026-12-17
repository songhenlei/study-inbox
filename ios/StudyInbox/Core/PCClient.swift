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

    var errorDescription: String? {
        switch self {
        case .missingAddress:
            return "请先在「设置」中填写电脑根地址"
        case .invalidAddress:
            return "电脑根地址格式无效，请填写如 http://192.168.1.8:8789"
        case .outdatedServer:
            return "电脑端版本太旧，请更新电脑端"
        case .unauthorized:
            return "鉴权失败，请检查「设置」中的 Agent Token"
        case let .serverError(status, detail):
            if let detail, !detail.isEmpty { return detail }
            return "电脑服务返回错误（HTTP \(status)）"
        case .timeout:
            return "连接电脑超时，请检查网络后重试"
        case .network:
            return "无法连接电脑，请检查局域网或 Tailscale 状态"
        case .invalidResponse:
            return "电脑返回的数据格式无效"
        }
    }
}

enum PCClient {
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
