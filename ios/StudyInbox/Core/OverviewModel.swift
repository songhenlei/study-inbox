import SwiftUI

@MainActor
final class OverviewModel: ObservableObject {
    @Published private(set) var cached: CachedOverview?
    @Published private(set) var loading = false
    @Published private(set) var writing = false
    @Published private(set) var isOfflineCache = false
    @Published private(set) var errorMessage: String?

    private let cache: OverviewCache?

    init(cache: OverviewCache? = OverviewCache.defaultCache()) {
        self.cache = cache
        if let existing = cache?.load() {
            cached = existing
            isOfflineCache = true
        }
    }

    var overview: OverviewResponse? { cached?.overview }
    var cachedAt: String? { cached?.cachedAt }

    var resolvedTerm: ResolvedTerm {
        TermScheduleLogic.resolveTerm(overview?.term)
    }

    func refresh(address: String, token: String) async {
        guard !loading else { return }
        let trimmed = address.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            isOfflineCache = cached != nil
            errorMessage = cached == nil ? PCClientError.missingAddress.errorDescription : "未设置电脑地址，当前显示本地缓存"
            return
        }
        loading = true
        defer { loading = false }
        do {
            let response = try await PCClient.fetchOverview(address: trimmed, token: token)
            let snapshot = CachedOverview(overview: response, cachedAt: TaskRules.clock())
            try? cache?.save(snapshot)
            cached = snapshot
            isOfflineCache = false
            errorMessage = nil
        } catch {
            // Preserve old cache on any error (including 404 outdated server).
            isOfflineCache = cached != nil
            errorMessage = error.localizedDescription
        }
    }

    func toggleGradeIgnored(_ grade: GradeRow, address: String, token: String) async -> String? {
        guard !writing else { return nil }
        writing = true
        defer { writing = false }
        let nextIgnored = !(grade.ignored ?? false)
        do {
            try await PCClient.setGradeIgnored(course: grade.course, ignored: nextIgnored, address: address, token: token)
            await refresh(address: address, token: token)
            return nil
        } catch {
            return error.localizedDescription
        }
    }

    func createSchedule(_ input: ScheduleWriteInput, address: String, token: String) async -> String? {
        guard !writing else { return nil }
        writing = true
        defer { writing = false }
        do {
            _ = try await PCClient.createSchedule(input, address: address, token: token)
            await refresh(address: address, token: token)
            return nil
        } catch {
            return error.localizedDescription
        }
    }

    func updateSchedule(id: Int, _ input: ScheduleWriteInput, address: String, token: String) async -> String? {
        guard !writing else { return nil }
        writing = true
        defer { writing = false }
        do {
            _ = try await PCClient.updateSchedule(id: id, input, address: address, token: token)
            await refresh(address: address, token: token)
            return nil
        } catch {
            return error.localizedDescription
        }
    }

    func deleteSchedule(id: Int, address: String, token: String) async -> String? {
        guard !writing else { return nil }
        writing = true
        defer { writing = false }
        do {
            try await PCClient.deleteSchedule(id: id, address: address, token: token)
            await refresh(address: address, token: token)
            return nil
        } catch {
            return error.localizedDescription
        }
    }

    func exportICSFile(address: String, token: String) async throws -> URL {
        let data = try await PCClient.exportScheduleICS(address: address, token: token)
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("study-inbox-export", isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let fileURL = dir.appendingPathComponent("study-inbox-schedule.ics")
        try data.write(to: fileURL, options: .atomic)
        return fileURL
    }
}
