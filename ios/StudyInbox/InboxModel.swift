import SwiftUI
import BackgroundTasks
import WebKit

@MainActor
final class InboxModel: ObservableObject {
    @Published private(set) var state = TaskState()
    @Published private(set) var busy = false
    @Published private(set) var message = ""
    @Published private(set) var loggedIn = Set<Platform>()
    private var store: TaskStore?
    private var started = false

    var databasePath: String { store?.url.path ?? "不可用" }

    var lastSync: Date? {
        state.meta["syncedAt"].flatMap { TaskRules.formatter().date(from: $0) }
    }

    func issue(for platform: Platform) -> String? {
        guard loggedIn.contains(platform) else { return nil }
        return state.meta["issue." + platform.id]
    }

    func syncAll(overview: OverviewModel) async {
        guard !busy else { return }
        _ = await sync()
        guard !Task.isCancelled else { return }
        let address = UserDefaults.standard.string(forKey: "pcAddress") ?? ""
        if !address.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            let token = UserDefaults.standard.string(forKey: "pcToken") ?? ""
            await overview.refresh(address: address, token: token)
        }
    }

    init(databaseURL: URL? = nil) {
        do {
            let url = try databaseURL ?? FileManager.default.url(
                for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true
            ).appendingPathComponent("study_inbox.db")
            let opened = try TaskStore(url: url)
            // save() replaces all tables. Never enable writes from an empty state after a failed decode.
            state = try opened.load()
            store = opened
        } catch { message = "无法读取本地数据库 · " + error.localizedDescription }
    }

    func reload() {
        guard let store else { return }
        do { state = try store.load() }
        catch { message = "读取失败 · " + error.localizedDescription }
    }

    func start(overview: OverviewModel) async {
        guard !started else { return }
        started = true
        await syncAll(overview: overview)
    }

    func recordLogin(_ platform: Platform) async -> Bool {
        guard store != nil else { return false }
        let cookies = await WebSession.cookies()
        guard SavedCookies.save(cookies, for: platform) else {
            message = "无法保存平台登录信息"
            return false
        }
        if save({
            $0.meta["login." + platform.id] = "yes"
            $0.meta["state." + platform.id] = "已登录"
            $0.meta["issue." + platform.id] = nil
        }) {
            loggedIn.insert(platform)
            return true
        }
        return false
    }

    @discardableResult
    func clear(_ platform: Platform) async -> Bool {
        guard !busy else { return false }
        busy = true
        defer { busy = false }
        guard save({
            $0.meta["login." + platform.id] = "no"
            $0.meta["state." + platform.id] = "未登录"
            $0.meta["issue." + platform.id] = nil
        }) else { return false }
        loggedIn.remove(platform)
        SavedCookies.clear(platform)
        await WebSession.clear(platform)
        return true
    }

    func edit(_ task: StudyTask, _ operation: String, status: String? = nil) {
        _ = save { $0.edit(task, operation: DeviceOp(op: operation, id: task.id, status: status)) }
    }

    func ignoreCourse(_ course: OnlineCourse) {
        // Store a local course entry so a hidden online course can also be restored offline.
        let task = state.tasks[course.taskID] ?? StudyTask(
            course.source, "course:" + course.course_id, "course", course.name,
            course: course.name, url: course.open_url, kind: "course"
        )
        _ = save {
            $0.tasks[task.id] = task
            $0.edit(task, operation: DeviceOp(op: "ignore", id: task.id, status: nil))
        }
    }

    func applyAgentPlan(_ plan: PendingTaskPlan) throws {
        guard let store else {
            throw DatabaseError(errorDescription: "本地数据库不可用")
        }
        let next = try AgentTaskOps.commit(plan: plan, store: store, currentState: state)
        state = next
    }

    func sync() async -> Bool {
        guard !busy, store != nil else { return false }
        message = ""
        busy = true
        defer { busy = false }
        var cookies = await WebSession.cookies()
        for platform in Platform.allCases where state.meta["login." + platform.id] == "yes" {
            let current = cookies.filter { platform.owns(host: $0.domain) }
            for cookie in SavedCookies.read(platform) where !current.contains(where: {
                $0.name == cookie.name && $0.domain == cookie.domain && $0.path == cookie.path
            }) {
                await WebSession.restore(cookie)
                cookies.append(cookie)
            }
        }
        loggedIn = Set(Platform.allCases.filter { platform in
            let mark = state.meta["login." + platform.id]
            return mark != "no" && (mark == "yes" || platform.hasSession(cookies))
        })
        guard !loggedIn.isEmpty else { return true }
        var success = true
        for platform in Platform.allCases where loggedIn.contains(platform) {
            if Task.isCancelled { return false }
            let key = "state." + platform.id
            let issueKey = "issue." + platform.id
            do {
                let jar = URLSessionConfiguration.ephemeral.httpCookieStorage!
                for cookie in cookies where platform.owns(host: cookie.domain) { jar.setCookie(cookie) }
                let fetcher = PlatformFetcher(platform: platform, cookies: jar, fallback: { url in
                    try await HTMLLoader().load(url)
                })
                let result = try await fetcher.fetch()
                try Task.checkCancellation()
                let status = ["本地已同步 \(result.items.count) 条", result.note].compactMap { $0 }.joined(separator: " · ")
                guard save({
                    $0.ingest(result.items)
                    $0.meta[key] = status
                    $0.meta[issueKey] = result.note == nil ? nil : "部分内容未同步，请稍后重试"
                    $0.meta["syncedAt"] = TaskRules.clock()
                }) else { success = false; continue }
                if let address = UserDefaults.standard.string(forKey: "pcAddress"),
                   !address.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    do {
                        try await push(platform, address: address, fetched: result.items)
                        if !save({ $0.meta[key] = status + " · 电脑已同步" }) { success = false }
                    } catch {
                        if Task.isCancelled { return false }
                        success = false
                        let reason = (error as? PCClientError)?.errorDescription ?? "电脑同步失败，请稍后重试"
                        _ = save {
                            $0.meta[key] = status + " · 电脑同步失败，待下次重试"
                            $0.meta[issueKey] = "手机已更新，\(reason)"
                        }
                    }
                }
            } catch {
                if Task.isCancelled { return false }
                success = false
                let failure = (error as? FetchError) ?? .error
                let issue: String
                switch failure {
                case .needs_reauth: issue = "登录已失效，请重新登录"
                case .needs_vpn: issue = "请连接校园网或零信任"
                case .error: issue = "同步失败，请稍后重试"
                }
                _ = save {
                    $0.meta[key] = failure.rawValue + " · 保留原有任务"
                    $0.meta[issueKey] = issue
                }
            }
        }
        return success
    }

    private func push(_ platform: Platform, address: String, fetched: [StudyTask]) async throws {
        let device = state.meta["device_id"] ?? "ios-" + UUID().uuidString.lowercased()
        if state.meta["device_id"] == nil {
            guard save({ $0.meta["device_id"] = device }) else { throw URLError(.cannotWriteToFile) }
        }
        let pending = state.pending.filter { $0.1.platform == platform.id }
        let items = state.syncSnapshot(platform: platform.id, fetched: fetched)
        let body = DeviceRequest(device_id: device, platform: platform.id, items: items, ops: pending.map { $0.1.wire })
        let token = UserDefaults.standard.string(forKey: "pcToken") ?? ""
        let response = try await DeviceSync.push(body, address: address, token: token)
        try Task.checkCancellation()
        guard save({ $0.accept(response, sent: Set(pending.map { $0.0 })) }) else { throw URLError(.cannotWriteToFile) }
    }

    @discardableResult
    private func save(_ edit: (inout TaskState) -> Void) -> Bool {
        guard let store else { return false }
        var next = state
        edit(&next)
        do {
            try store.save(next)
            state = next
            return true
        } catch {
            message = "保存失败 · " + error.localizedDescription
            return false
        }
    }
}

@MainActor
enum RefreshScheduler {
    static let identifier = "org.studyinbox.ios.refresh"

    static func register(_ model: InboxModel) {
        BGTaskScheduler.shared.register(forTaskWithIdentifier: identifier, using: nil) { task in
            Task { @MainActor in
                schedule()
                let work = Task { @MainActor in await model.sync() }
                task.expirationHandler = { work.cancel() }
                let success = await work.value
                task.setTaskCompleted(success: success && !work.isCancelled)
            }
        }
    }

    static func schedule() {
        let request = BGAppRefreshTaskRequest(identifier: identifier)
        request.earliestBeginDate = Date(timeIntervalSinceNow: 15 * 60)
        try? BGTaskScheduler.shared.submit(request)
    }
}
