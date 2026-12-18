import Foundation

struct DeviceOp: Codable {
    let op: String
    let id: String
    let status: String?
}

struct DeviceRequest: Encodable {
    let device_id: String
    let platform: String
    let claim = false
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
    var status_overrides: [String]? = nil
}

enum DeviceSync {
    static func push(_ payload: DeviceRequest, address: String, token: String,
                     transport: PCClient.Transport = PCClient.perform) async throws -> DeviceResponse {
        let url = try PCClient.rootURL(from: address)
        var request = URLRequest(url: url.appendingPathComponent("api/device/sync"), timeoutInterval: 60)
        request.httpMethod = "POST"
        request.httpBody = try JSONEncoder().encode(payload)
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        PCClient.applyToken(token, to: &request)
        let (data, http) = try await PCClient.sendWrite(request, transport: transport)
        if http.statusCode == 404 { throw PCClientError.outdatedServer }
        try PCClient.validateStatus(http, data: data, token: token)
        guard let response = try? JSONDecoder().decode(DeviceResponse.self, from: data) else {
            throw PCClientError.invalidResponse
        }
        let ids = response.items.map(\.id)
        guard response.ok, response.platform == payload.platform, Set(ids).count == ids.count,
              response.items.allSatisfy({ $0.source == payload.platform && !$0.id.isEmpty && $0.shared }) else {
            throw PCClientError.invalidResponse
        }
        return response
    }
}
