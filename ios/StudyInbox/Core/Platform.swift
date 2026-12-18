import Foundation

enum Platform: String, CaseIterable, Identifiable {
    case yiban, yuketang, jw, mooc, chaoxing
    var id: String { rawValue }
    static let desktopUA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36"

    var label: String {
        switch self {
        case .yiban: return "易班优课"
        case .yuketang: return "雨课堂"
        case .jw: return "教务"
        case .mooc: return "中国大学 MOOC"
        case .chaoxing: return "学习通"
        }
    }

    var login: URL {
        let value: String
        switch self {
        case .yiban: value = "https://www.yiban.cn/login"
        case .yuketang: value = "https://www.yuketang.cn/web"
        case .jw: value = "https://jwglxt.zstu.edu.cn/sso/jasiglogin"
        case .mooc: value = "https://www.icourse163.org/member/login.htm"
        case .chaoxing: value = "https://passport2.chaoxing.com/login?fid=&newversion=true&refer=https%3A%2F%2Fi.chaoxing.com"
        }
        return URL(string: value)!
    }

    func owns(host: String) -> Bool {
        let clean = host.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: "."))
        let roots: [String]
        switch self {
        case .yiban: roots = ["yiban.cn", "yooc.me"]
        case .yuketang: roots = ["yuketang.cn"]
        case .jw: roots = ["jwglxt.zstu.edu.cn", "sso.zstu.edu.cn"]
        case .mooc: roots = ["icourse163.org"]
        case .chaoxing: roots = ["chaoxing.com"]
        }
        return roots.contains { clean == $0 || clean.hasSuffix("." + $0) }
    }

    func hasSession(_ cookies: [HTTPCookie]) -> Bool {
        cookies.contains { cookie in
            guard owns(host: cookie.domain), !cookie.value.isEmpty,
                  cookie.expiresDate.map({ $0 > Date() }) ?? true else { return false }
            switch self {
            case .yiban:
                return cookie.domain.hasSuffix("yooc.me") ?
                    ["user_token", "sessionid", "yiban_id", "user_id"].contains(cookie.name) : cookie.name == "yiban_user_token"
            case .yuketang: return cookie.name == "sessionid"
            case .jw: return false
            case .mooc: return ["STUDY_SESS", "STUDY_INFO", "P_INFO"].contains(cookie.name)
            case .chaoxing: return ["_uid", "uf"].contains(cookie.name)
            }
        }
    }

    func ready(at url: URL, cookies: [HTTPCookie]) -> Bool {
        guard let host = url.host, owns(host: host), url.scheme == "https" else { return false }
        let path = url.path
        switch self {
        case .yiban:
            return hasSession(cookies) &&
                (host == "www.yiban.cn" && path != "/login" && !path.hasPrefix("/login/") ||
                 host == "www.yooc.me" && (path.hasPrefix("/group/") || path.hasPrefix("/dashboard")))
        case .jw: return host == "jwglxt.zstu.edu.cn" && path == "/jwglxt/xtgl/index_initMenu.html"
        case .yuketang: return hasSession(cookies) || path == "/v2/web/index" || path.hasPrefix("/v2/web/index/")
        case .chaoxing: return host != "passport2.chaoxing.com" && (hasSession(cookies) || path.hasPrefix("/base"))
        case .mooc: return hasSession(cookies)
        }
    }
}
