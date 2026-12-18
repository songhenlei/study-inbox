import Foundation
import Security

struct AgentConfig: Equatable {
    var baseURL: String
    var model: String
    var keySaved: Bool

    var isConfigured: Bool {
        !baseURL.isEmpty && !model.isEmpty && keySaved
    }
}

enum AgentConfigError: LocalizedError, Equatable {
    case invalidBaseURL
    case emptyModel
    case invalidKey
    case missingKey
    case changedService
    case keyLeakedInFields
    case keychainFailed

    var errorDescription: String? {
        switch self {
        case .invalidBaseURL:
            return "Base URL 须为有效的 http/https 地址，且不能包含凭据、查询参数或片段"
        case .emptyModel:
            return "请填写有效的模型名称"
        case .invalidKey:
            return "API Key 格式无效（仅允许可见 ASCII 字符）"
        case .missingKey:
            return "请填写 API Key"
        case .changedService:
            return "模型服务地址已更换，请重新填写该服务的 API Key"
        case .keyLeakedInFields:
            return "请仅在 API Key 输入框中填写凭据"
        case .keychainFailed:
            return "无法将 API Key 保存到本机 Keychain"
        }
    }
}

protocol AgentSecretStore {
    func readKey() -> String?
    func saveKey(_ key: String) -> Bool
    func deleteKey()
}

final class AgentKeychainStore: AgentSecretStore {
    private let service: String
    private let account: String

    init(service: String = "org.studyinbox.ios.agent", account: String = "openai-api-key") {
        self.service = service
        self.account = account
    }

    private var baseQuery: [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account
        ]
    }

    func readKey() -> String? {
        var query = baseQuery
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess,
              let data = result as? Data,
              let key = String(data: data, encoding: .utf8),
              !key.isEmpty else {
            return nil
        }
        return key
    }

    func saveKey(_ key: String) -> Bool {
        let data = Data(key.utf8)
        let status = SecItemUpdate(baseQuery as CFDictionary, [kSecValueData as String: data] as CFDictionary)
        if status == errSecSuccess { return true }
        guard status == errSecItemNotFound else { return false }
        var item = baseQuery
        item[kSecValueData as String] = data
        item[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        return SecItemAdd(item as CFDictionary, nil) == errSecSuccess
    }

    func deleteKey() {
        SecItemDelete(baseQuery as CFDictionary)
    }
}

enum AgentConfigValidator {
    static func validate(
        baseURL rawBaseURL: String,
        model rawModel: String,
        inputKey rawKey: String?,
        existingKey: String?
    ) throws -> (baseURL: String, model: String, key: String) {
        let trimmedBase = rawBaseURL.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedBase.isEmpty, trimmedBase.count <= 2048,
              let comps = URLComponents(string: trimmedBase),
              let scheme = comps.scheme?.lowercased(), ["http", "https"].contains(scheme),
              let host = comps.host, !host.isEmpty,
              comps.user == nil, comps.password == nil,
              comps.query == nil, comps.fragment == nil,
              let normalizedURL = comps.url else {
            throw AgentConfigError.invalidBaseURL
        }
        var base = normalizedURL.absoluteString
        while base.hasSuffix("/") {
            base.removeLast()
        }

        let model = rawModel.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !model.isEmpty, model.count <= 512 else {
            throw AgentConfigError.emptyModel
        }

        let trimmedInputKey = rawKey?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let resolvedKey: String
        if !trimmedInputKey.isEmpty {
            guard trimmedInputKey.count <= 8192,
                  trimmedInputKey.utf8.allSatisfy({ (33...126).contains($0) }) else {
                throw AgentConfigError.invalidKey
            }
            resolvedKey = trimmedInputKey
        } else if let existingKey, !existingKey.isEmpty {
            resolvedKey = existingKey
        } else {
            throw AgentConfigError.missingKey
        }

        if [resolvedKey, existingKey ?? ""].contains(where: { !$0.isEmpty && (base.contains($0) || model.contains($0)) }) {
            throw AgentConfigError.keyLeakedInFields
        }

        return (base, model, resolvedKey)
    }

    static func endpointURL(from baseURL: String) -> URL? {
        var trimmed = baseURL.trimmingCharacters(in: .whitespacesAndNewlines)
        while trimmed.hasSuffix("/") { trimmed.removeLast() }
        guard !trimmed.isEmpty else { return nil }
        let path = trimmed.hasSuffix("/chat/completions") ? trimmed : trimmed + "/chat/completions"
        guard let comps = URLComponents(string: path),
              let scheme = comps.scheme?.lowercased(), ["http", "https"].contains(scheme),
              let host = comps.host, !host.isEmpty,
              comps.user == nil, comps.password == nil,
              comps.query == nil, comps.fragment == nil else {
            return nil
        }
        return comps.url
    }

    static func shouldUseLowReasoningEffort(baseURL: String, model: String) -> Bool {
        if model.lowercased().contains("deepseek") {
            return true
        }
        let lowerBase = baseURL.lowercased()
        if let host = URL(string: lowerBase)?.host, host == "api.deepseek.com" || host.hasSuffix(".deepseek.com") {
            return true
        }
        return false
    }

    static func redact(_ text: String, secrets: [String]) -> String {
        var output = text
        for secret in secrets.sorted(by: { $0.count > $1.count }) where !secret.isEmpty {
            output = output.replacingOccurrences(of: secret, with: "[已隐藏]")
        }
        return output
    }
}

final class AgentConfigStore {
    private let defaults: UserDefaults
    private let secretStore: AgentSecretStore
    private let baseURLKey = "agentBaseURL"
    private let modelKey = "agentModel"

    init(defaults: UserDefaults = .standard, secretStore: AgentSecretStore = AgentKeychainStore()) {
        self.defaults = defaults
        self.secretStore = secretStore
    }

    func loadPublic() -> AgentConfig {
        let baseURL = defaults.string(forKey: baseURLKey) ?? ""
        let model = defaults.string(forKey: modelKey) ?? ""
        let keySaved = !(secretStore.readKey() ?? "").isEmpty
        return AgentConfig(baseURL: baseURL, model: model, keySaved: keySaved)
    }

    func readAPIKey() -> String? {
        secretStore.readKey()
    }

    func redactionSecrets(apiKey: String? = nil) -> [String] {
        let token = defaults.string(forKey: "pcToken")?.trimmingCharacters(in: .whitespacesAndNewlines)
        return [apiKey ?? readAPIKey(), token].compactMap { $0 }.filter { !$0.isEmpty }
    }

    func save(baseURL: String, model: String, inputKey: String?) throws -> AgentConfig {
        let existingKey = secretStore.readKey()
        let validated = try AgentConfigValidator.validate(
            baseURL: baseURL,
            model: model,
            inputKey: inputKey,
            existingKey: existingKey
        )
        let keyChanged = (inputKey?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty == false)
        if !keyChanged {
            // A blank key may reuse credentials only within the previously configured origin.
            guard let previous = defaults.string(forKey: baseURLKey).flatMap({ URL(string: $0) }),
                  let next = URL(string: validated.baseURL),
                  previous.scheme?.lowercased() == next.scheme?.lowercased(),
                  previous.host?.lowercased() == next.host?.lowercased(),
                  previous.port == next.port else { throw AgentConfigError.changedService }
        }
        if keyChanged {
            guard secretStore.saveKey(validated.key) else {
                throw AgentConfigError.keychainFailed
            }
        }
        defaults.set(validated.baseURL, forKey: baseURLKey)
        defaults.set(validated.model, forKey: modelKey)
        return AgentConfig(baseURL: validated.baseURL, model: validated.model, keySaved: true)
    }

    func clearKey() -> AgentConfig {
        secretStore.deleteKey()
        return loadPublic()
    }
}
