import Foundation
import Security

enum SavedCookies {
    private struct Cookie: Codable {
        let name: String
        let value: String
        let domain: String
        let path: String
        let secure: Bool
        let httpOnly: Bool
        let expires: Date?

        init(_ cookie: HTTPCookie) {
            name = cookie.name
            value = cookie.value
            domain = cookie.domain
            path = cookie.path
            secure = cookie.isSecure
            httpOnly = cookie.isHTTPOnly
            expires = cookie.expiresDate
        }

        var httpCookie: HTTPCookie? {
            if let expires, expires <= Date() { return nil }
            var properties: [HTTPCookiePropertyKey: Any] = [
                .name: name, .value: value, .domain: domain, .path: path
            ]
            if secure { properties[.secure] = "TRUE" }
            if httpOnly { properties[HTTPCookiePropertyKey(rawValue: "HttpOnly")] = "TRUE" }
            if let expires { properties[.expires] = expires }
            return HTTPCookie(properties: properties)
        }
    }

    private static func query(_ platform: Platform) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: "org.studyinbox.ios.platform-cookies",
         kSecAttrAccount as String: platform.id]
    }

    static func read(_ platform: Platform) -> [HTTPCookie] {
        var query = query(platform)
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess,
              let data = result as? Data,
              let cookies = try? JSONDecoder().decode([Cookie].self, from: data) else { return [] }
        return cookies.compactMap(\.httpCookie)
    }

    static func save(_ cookies: [HTTPCookie], for platform: Platform) -> Bool {
        let scoped = cookies.filter {
            platform.owns(host: $0.domain) && ($0.expiresDate.map { $0 > Date() } ?? true)
        }
        guard let data = try? JSONEncoder().encode(scoped.map(Cookie.init)) else { return false }
        let key = query(platform)
        let changes = [kSecValueData as String: data]
        let status = SecItemUpdate(key as CFDictionary, changes as CFDictionary)
        if status == errSecSuccess { return true }
        guard status == errSecItemNotFound else { return false }
        var item = key
        item[kSecValueData as String] = data
        item[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        return SecItemAdd(item as CFDictionary, nil) == errSecSuccess
    }

    static func clear(_ platform: Platform) {
        SecItemDelete(query(platform) as CFDictionary)
    }
}
