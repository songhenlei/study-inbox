import Foundation

struct DeviceOp: Codable {
    let op: String
    let id: String
    let status: String?
}

struct DeviceRequest: Encodable {
    let device_id: String
    let platform: String
    let claim = true
    let items: [StudyTask]
    let ops: [DeviceOp]
    var client_time = TaskRules.clock() + "+08:00"
}

struct DeviceResponse: Decodable {
    let ok: Bool
    let platform: String
    let revision: Int
    let items: [StudyTask]
    let ignored: [String]
    let deleted: [String]
}

enum DeviceSync {
    static func push(_ payload: DeviceRequest, address: String, token: String) async throws -> DeviceResponse {
        let raw = address.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let root = URLComponents(string: raw.contains("://") ? raw : "http://" + raw),
              let scheme = root.scheme, ["http", "https"].contains(scheme), root.host != nil,
              root.user == nil, root.password == nil, root.query == nil, root.fragment == nil,
              ["", "/"].contains(root.path), let url = root.url else { throw URLError(.badURL) }

        var request = URLRequest(url: url.appendingPathComponent("api/device/sync"), timeoutInterval: 60)
        request.httpMethod = "POST"
        request.httpBody = try JSONEncoder().encode(payload)
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let secret = token.trimmingCharacters(in: .whitespacesAndNewlines)
        if !secret.isEmpty {
            request.setValue(secret, forHTTPHeaderField: "X-Study-Inbox-Agent-Token")
            request.setValue("Bearer " + secret, forHTTPHeaderField: "Authorization")
        }

        let result: (Data, URLResponse)
        do {
            result = try await send(request)
        } catch let error as URLError where error.code == .networkConnectionLost {
            result = try await send(request)
        }

        guard let http = result.1 as? HTTPURLResponse, (200..<300).contains(http.statusCode) else {
            throw URLError(.badServerResponse)
        }
        let response = try JSONDecoder().decode(DeviceResponse.self, from: result.0)
        let ids = response.items.map(\.id)
        guard response.ok, response.platform == payload.platform, Set(ids).count == ids.count,
              response.items.allSatisfy({ $0.source == payload.platform && !$0.id.isEmpty && $0.shared }) else {
            throw URLError(.cannotParseResponse)
        }
        return response
    }

    private static func send(_ request: URLRequest) async throws -> (Data, URLResponse) {
        let session = URLSession(configuration: .ephemeral, delegate: NoRedirect(), delegateQueue: nil)
        defer { session.finishTasksAndInvalidate() }
        return try await session.data(for: request)
    }
}

private final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}
