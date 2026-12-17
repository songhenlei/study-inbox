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

    var databasePath: String { store?.url.lastPathComponent ?? "不可用" }

    init() {
        do {
            let directory = try FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask,
                                                        appropriateFor: nil, create: true)
            store = try TaskStore(url: directory.appendingPathComponent("study_inbox.db"))
            if let store { state = try store.load() }
        } catch { message = "无法读取本地数据库 · " + error.localizedDescription }
    }

    func reload() {
        guard let store else { return }
        do { state = try store.load() }
        catch { message = "读取失败 · " + error.localizedDescription }
    }

    func start() async {
        guard !started else { return }
        started = true
        _ = await sync()
    }

    func recordLogin(_ platform: Platform) async {
        let cookies = await WebSession.cookies()
        guard SavedCookies.save(cookies, for: platform) else {
            message = "无法保存平台登录态"
            return
        }
        if save({ $0.meta["login." + platform.id] = "yes"; $0.meta["state." + platform.id] = "已登录" }) {
            loggedIn.insert(platform)
        }
    }

    func clear(_ platform: Platform) async {
        guard !busy else { return }
        busy = true
        defer { busy = false }
        guard save({ $0.meta["login." + platform.id] = "no"; $0.meta["state." + platform.id] = "未登录" }) else { return }
        loggedIn.remove(platform)
        SavedCookies.clear(platform)
        await WebSession.clear(platform)
    }

    func edit(_ task: StudyTask, _ operation: String, status: String? = nil) {
        _ = save { $0.edit(task, operation: DeviceOp(op: operation, id: task.id, status: status)) }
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
            do {
                let jar = URLSessionConfiguration.ephemeral.httpCookieStorage!
                for cookie in cookies where platform.owns(host: cookie.domain) { jar.setCookie(cookie) }
                let fetcher = PlatformFetcher(platform: platform, cookies: jar, fallback: { url in
                    try await HTMLLoader().load(url)
                })
                let result = try await fetcher.fetch()
                try Task.checkCancellation()
                let status = ["本地已同步 \(result.items.count) 条", result.note].compactMap { $0 }.joined(separator: " · ")
                guard save({ $0.ingest(result.items); $0.meta[key] = status }) else { success = false; continue }
                if let address = UserDefaults.standard.string(forKey: "pcAddress"),
                   !address.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    do {
                        try await push(platform, address: address)
                        if !save({ $0.meta[key] = status + " · 电脑已同步" }) { success = false }
                    } catch {
                        success = false
                        _ = save { $0.meta[key] = status + " · 电脑同步失败，待下次重试" }
                    }
                }
            } catch {
                if Task.isCancelled { return false }
                success = false
                let code = (error as? FetchError)?.rawValue ?? "error"
                _ = save { $0.meta[key] = code + " · 保留原有任务" }
            }
        }
        return success
    }

    private func push(_ platform: Platform, address: String) async throws {
        let device = state.meta["device_id"] ?? "ios-" + UUID().uuidString.lowercased()
        if state.meta["device_id"] == nil {
            guard save({ $0.meta["device_id"] = device }) else { throw URLError(.cannotWriteToFile) }
        }
        let pending = state.pending.filter { $0.1.platform == platform.id }
        let items = state.tasks.values.filter { $0.source == platform.id && $0.shared }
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
