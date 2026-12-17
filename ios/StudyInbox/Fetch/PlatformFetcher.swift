import Foundation

enum FetchError: String, Error {
    case needs_reauth, needs_vpn, error
}

struct Page {
    let status: Int
    let url: URL
    let body: String
}

struct PlatformFetcher {
    let platform: Platform
    let cookies: HTTPCookieStorage
    var fallback: ((URL) async throws -> (URL, String))?

    func fetch() async throws -> (items: [StudyTask], note: String?) {
        let now = TaskRules.clock()
        switch platform {
        case .yiban: return (try await yiban(now), nil)
        case .yuketang: return try await yuketang(now)
        case .jw: return (try await jw(now), nil)
        case .mooc: return try await mooc(now)
        case .chaoxing: return try await chaoxing(now)
        }
    }

    private func page(_ raw: String, referer: String, body: String? = nil, headers: [String: String] = [:],
                      optional: Bool = false) async throws -> Page {
        guard let url = URL(string: raw), url.scheme == "https", let host = url.host, platform.owns(host: host) else {
            throw FetchError.error
        }
        let config = URLSessionConfiguration.ephemeral
        config.httpCookieStorage = cookies
        config.timeoutIntervalForRequest = 25
        config.timeoutIntervalForResource = 25
        let session = URLSession(configuration: config, delegate: PlatformRedirect(platform), delegateQueue: nil)
        defer { session.finishTasksAndInvalidate() }
        var request = URLRequest(url: url)
        request.setValue(Platform.desktopUA, forHTTPHeaderField: "User-Agent")
        request.setValue(referer, forHTTPHeaderField: "Referer")
        if let body {
            request.httpMethod = "POST"
            request.httpBody = Data(body.utf8)
            request.setValue("application/x-www-form-urlencoded;charset=UTF-8", forHTTPHeaderField: "Content-Type")
        }
        for (key, value) in headers { request.setValue(value, forHTTPHeaderField: key) }
        let result: (Data, URLResponse)
        do { result = try await session.data(for: request) }
        catch let error as URLError where platform == .jw && error.code != .cancelled { throw FetchError.needs_vpn }
        guard let http = result.1 as? HTTPURLResponse, let final = http.url else { throw FetchError.error }
        let text = String(data: result.0, encoding: .utf8) ?? String(decoding: result.0, as: UTF8.self)
        if http.statusCode == 483 || text.contains("仅限内网") || (platform == .jw && text.contains("零信任")) {
            throw FetchError.needs_vpn
        }
        let login = final.path
        if [401, 403].contains(http.statusCode) ||
            (platform == .jw && (final.host == "sso.zstu.edu.cn" || login.contains("login_slogin"))) ||
            (platform == .yiban && login.hasPrefix("/login")) ||
            (platform == .chaoxing && final.host == "passport2.chaoxing.com") {
            throw FetchError.needs_reauth
        }
        guard optional || (200..<300).contains(http.statusCode) else { throw FetchError.error }
        return Page(status: http.statusCode, url: final, body: text)
    }

    private func yiban(_ now: String) async throws -> [StudyTask] {
        let root = YibanParser.root
        let joined = try await page(root + "/group/joined?_=\(Int64(Date().timeIntervalSince1970 * 1000))&page=1",
                                    referer: root + "/dashboard/mygroup")
        guard json(joined.body)?["items"] is [Row] else { throw FetchError.needs_reauth }
        var items: [StudyTask] = []
        for (id, name) in YibanParser.groups(joined.body).prefix(30) {
            let group = root + "/group/" + id
            let homework = try await page(group + "/homeworks", referer: root + "/")
            let exams = try await page(group + "/exams", referer: root + "/")
            var details: [String: String] = [:]
            for row in YibanParser.homeworks(homework.body).prefix(40) {
                if let link = row.link, URL(string: link)?.host == "www.yooc.me" {
                    let detail = try await page(link, referer: group + "/homeworks", optional: true)
                    if detail.status == 200 { details[link] = detail.body }
                }
            }
            items += YibanParser.tasks(id, name, homework.body, exams.body, details: details, now: now)
        }
        return items
    }

    private func yuketang(_ now: String) async throws -> ([StudyTask], String?) {
        let root = YuketangParser.root
        let home = root + "/v2/web/index"
        let courses = try await page(root + "/v2/api/web/courses/list?identity=2", referer: home, headers: ["Accept": "application/json"])
        guard let rooms = YuketangParser.classrooms(courses.body) else { throw FetchError.needs_reauth }
        var tasks = rooms.map { cid, name in
            StudyTask("yuketang", "course:" + cid, "course", name, course: name,
                      url: YuketangParser.courseURL(cid), kind: "course", now: now)
        }
        let upcoming = try await page(root + "/api/v3/classroom/on-lesson-upcoming-exam", referer: home, headers: ["Accept": "application/json"], optional: true)
        tasks += YuketangParser.upcoming(upcoming.body, now: now)
        var missed = max(0, rooms.count - 12)
        for (cid, name) in rooms.prefix(12) {
            let referer = YuketangParser.courseURL(cid)
            var headers = ["xtbz": "ykt", "xt-agent": "web", "uv-id": "2962", "university-id": "2962",
                           "classroom-id": cid, "Accept": "application/json"]
            let base = root + "/c27/online_courseware/course/classroom/\(cid)"
            let skuPage = try await page(base + "/0/sku_list/?term=latest&uv_id=2962&classroom_id=\(cid)",
                                         referer: referer, headers: headers, optional: true)
            let skuData = json(skuPage.body)?["data"] as? Row
            let skuRow = (skuData?["data_list"] as? [Row])?.first ?? [:]
            var todos: [Row] = []
            var obtainedTodos = false
            if let sku = YuketangParser.identifier(field(skuRow, "sku_id")) {
                headers["sku-id"] = sku
                let todo = try await page(base + "/\(sku)/todo_list/?client_type=web", referer: referer, headers: headers, optional: true)
                obtainedTodos = todo.status == 200
                todos = (json(todo.body)?["data"] as? Row)?["result"] as? [Row] ?? []
            }
            let logs = try await page(root + "/v2/api/web/logs/learn/\(cid)?actype=-1&page=0&offset=50&sort=-1",
                                      referer: referer, headers: headers, optional: true)
            if logs.status != 200 && !obtainedTodos { missed += 1 }
            tasks += YuketangParser.activities(cid, name, todos: todos,
                                               logs: (json(logs.body)?["data"] as? Row)?["activities"] as? [Row] ?? [], now: now)
        }
        return (tasks, missed > 0 ? "\(missed) 门课未读入待办或日志" : nil)
    }

    private func jw(_ now: String) async throws -> [StudyTask] {
        let year = Int(now.prefix(4)) ?? 0
        let autumn = (Int(now.dropFirst(5).prefix(2)) ?? 0) >= 8
        let term = "xnm=\(autumn ? year : year - 1)&xqm=\(autumn ? "3" : "12")"
        let body = term + "&queryModel.showCount=50&queryModel.currentPage=1"
        let headers = ["X-Requested-With": "XMLHttpRequest", "Accept": "application/json, text/javascript, */*; q=0.01"]
        let exams = try await page(JwParser.root + JwParser.examPath + "?doType=query&gnmkdm=N358105",
                                   referer: JwParser.notice, body: body, headers: headers)
        let scores = try await page(JwParser.root + "/cjcx/cjcx_cxXsgrcj.html?doType=query&gnmkdm=N305005",
                                    referer: JwParser.notice, body: body, headers: headers, optional: true)
        guard let rows = json(exams.body)?["items"] as? [Row] else { throw FetchError.error }
        var batches: [String: [String]] = [:]
        if exams.body.contains("未放开") || exams.body.contains("不可查") {
            let list = try await page(JwParser.root + "/ksglcommon/common_cxKsmcByXnxq.html?gnmkdm=N358105",
                                      referer: JwParser.notice, body: term, headers: headers, optional: true)
            let entries = (try? JSONSerialization.jsonObject(with: Data(list.body.utf8))) as? [Row] ?? []
            for entry in entries {
                guard let name = field(entry, "KSMC", "ksmc"), let id = field(entry, "KSMCDMB_ID", "ksmcdmb_id") else { continue }
                let sessions = try await page(JwParser.root + "/kwgl/kscx_cxKssjByKsmc.html?gnmkdm=N358105",
                                              referer: JwParser.notice, body: term + "&" + form([("ksmcdmb_id", id)]), headers: headers, optional: true)
                let dates = (try? JSONSerialization.jsonObject(with: Data(sessions.body.utf8))) as? [Row] ?? []
                batches[name] = dates.compactMap { field($0, "kssj", "text") }
            }
        }
        return JwParser.exams(rows, scores: json(scores.body)?["items"] as? [Row] ?? [], batches: batches, now: now)
    }

    private func mooc(_ now: String) async throws -> ([StudyTask], String?) {
        let root = MoocParser.root
        let jar = cookies.cookies(for: URL(string: root + "/")!) ?? []
        guard platform.hasSession(jar), let csrf = jar.first(where: { $0.name == "NTESSTUDYSI" && !$0.value.isEmpty })?.value else { throw FetchError.needs_reauth }
        let query = "?" + form([("csrfKey", csrf)])
        var seen = Set<String>()
        var courses: [(String, String, String?)] = []
        for index in 1...4 {
            let response = try await page(root + "/web/j/learnerCourseRpcBean.getMyLearnedCoursePanelList.rpc" + query,
                                          referer: root + "/", body: "type=30&p=\(index)&psize=20&courseType=0")
            guard let envelope = json(response.body), field(envelope, "code") == "0" else { throw FetchError.needs_reauth }
            let result = envelope["result"] as? Row ?? [:]
            let rows = result["result"] as? [Row] ?? []
            for row in rows {
                guard let id = field(row, "id") else { continue }
                let school = field(row["schoolPanel"] as? Row ?? [:], "shortName")
                let slug = school.map { $0 + "-" + id } ?? id
                if seen.insert(slug).inserted { courses.append((slug, field(row, "name") ?? slug, field(row["termPanel"] as? Row ?? [:], "id"))) }
            }
            let pagination = result["pagination"] as? Row ?? [:]
            let current = Int(field(pagination, "pageIndex", "page") ?? "") ?? index
            let total = Int(field(pagination, "totlePageCount", "totalPageCount", "pageCount") ?? "")
            let size = Int(field(pagination, "pageSize", "psize") ?? "") ?? 20
            if !(total.map { current < $0 } ?? (size > 0 && rows.count >= size)) { break }
        }
        var tasks: [StudyTask] = []
        var missed = max(0, courses.count - 12)
        for (slug, name, term) in courses.prefix(12) {
            guard let term else { missed += 1; continue }
            let response = try await page(root + "/web/j/courseBean.getNewExamList.rpc" + query, referer: root + "/learn/\(slug)?tid=\(term)",
                                          body: form([("termId", term)]), optional: true)
            if response.status == 200, field(json(response.body) ?? [:], "code") == "0" {
                tasks += MoocParser.exams(slug, name, term, response.body, now: now)
            } else { missed += 1 }
        }
        return (tasks, missed > 0 ? "\(missed) 门课的考试未读入" : nil)
    }

    private func chaoxing(_ now: String) async throws -> ([StudyTask], String?) {
        let home = "https://i.chaoxing.com/"
        let list = try await page("https://mooc1-api.chaoxing.com/mycourse/backclazzdata?view=json&rss=1", referer: home)
        guard let courses = ChaoxingParser.courses(list.body) else { throw FetchError.needs_reauth }
        var tasks: [StudyTask] = []
        var missed = max(0, courses.count - 12)
        for course in courses.prefix(12) {
            let middle = ChaoxingParser.middle(course)
            let response = try await page(middle, referer: home)
            if ["用户登录", "请先登录", "请登录"].contains(where: response.body.contains) && response.body.contains("密码") {
                throw FetchError.needs_reauth
            }
            var html = response.body
            var final = response.url.absoluteString
            if ChaoxingParser.list(course, html: html, url: final, exams: false) == nil,
               let fallback, let rendered = try? await fallback(response.url) {
                final = rendered.0.absoluteString
                html = rendered.1
            }
            for exams in [false, true] {
                guard let url = ChaoxingParser.list(course, html: html, url: final, exams: exams) else {
                    if !exams { missed += 1 }
                    continue
                }
                let taskPage = try await page(url, referer: middle, optional: true)
                if taskPage.status == 200 { tasks += ChaoxingParser.tasks(taskPage.body, course, exams: exams, now: now) }
                else if !exams { missed += 1 }
            }
        }
        return (tasks, missed > 0 ? "\(missed) 门课未读入作业，可能缺少 enc" : nil)
    }
}

private final class PlatformRedirect: NSObject, URLSessionTaskDelegate {
    let platform: Platform
    init(_ platform: Platform) { self.platform = platform }

    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        guard let url = request.url, url.scheme == "https", let host = url.host, platform.owns(host: host) else {
            completionHandler(nil)
            return
        }
        completionHandler(request)
    }
}
