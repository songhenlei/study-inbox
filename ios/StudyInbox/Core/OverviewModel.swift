import SwiftUI

@MainActor
final class OverviewModel: ObservableObject {
    @Published private(set) var cached: CachedOverview?
    @Published private(set) var loading = false
    @Published private(set) var writing = false
    @Published private(set) var isOfflineCache = false
    @Published private(set) var errorMessage: String?

    private let cache: OverviewCache?
    private let transport: PCClient.Transport
    private var refreshID = UUID()

    init(cache: OverviewCache? = OverviewCache.defaultCache(), transport: @escaping PCClient.Transport = PCClient.perform) {
        self.cache = cache
        self.transport = transport
        if let existing = cache?.load() {
            cached = existing
            isOfflineCache = true
        }
    }

    var overview: OverviewResponse? { cached?.overview }
    var cachedAt: String? { cached?.cachedAt }
    var isOffline: Bool { isOfflineCache || errorMessage != nil }

    var resolvedTerm: ResolvedTerm {
        TermScheduleLogic.resolveTerm(overview?.term)
    }

    func refresh(address: String, token: String, force: Bool = false) async {
        guard !writing, !loading || force else { return }
        await loadOverview(address: address, token: token)
    }

    private func loadOverview(address: String, token: String, saved: String? = nil) async {
        // An upload may finish while a pre-import read is in flight. Only the newest read can publish.
        let id = UUID()
        refreshID = id
        loading = true
        defer { if id == refreshID { loading = false } }
        let trimmed = address.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            isOfflineCache = cached != nil
            errorMessage = PCClientError.missingAddress.errorDescription
            return
        }
        do {
            let response = try await PCClient.fetchOverview(address: trimmed, token: token, transport: transport)
            guard id == refreshID, !Task.isCancelled else { return }
            let snapshot = CachedOverview(overview: response, cachedAt: TaskRules.clock())
            try? cache?.save(snapshot)
            cached = snapshot
            isOfflineCache = false
            errorMessage = nil
        } catch {
            guard id == refreshID, !Task.isCancelled else { return }
            // Preserve old cache on any error (including 404 outdated server).
            isOfflineCache = cached != nil
            let prefix = saved.map { "\($0)，刷新失败，请先下拉刷新。 " } ?? ""
            errorMessage = prefix + error.localizedDescription
        }
    }

    func importTimetablePDF(from url: URL, address: String, token: String) async throws -> Int {
        _ = try PCClient.rootURL(from: address)
        guard !writing else { throw PCClientError.writeInProgress }
        writing = true
        defer { writing = false }
        let data = try await Self.readPDF(url)
        try Task.checkCancellation()
        let count = try await PCClient.importTimetablePDF(
            data: data, filename: url.lastPathComponent, address: address, token: token, transport: transport
        )
        await loadOverview(address: address, token: token)
        return count
    }

    // Read outside the main actor. File providers may omit size metadata or deliver short reads.
    private nonisolated static func readPDF(_ url: URL) async throws -> Data {
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        try Task.checkCancellation()
        var coordinationError: NSError?
        var result: Result<Data, Error>?
        NSFileCoordinator(filePresenter: nil).coordinate(readingItemAt: url, options: .withoutChanges, error: &coordinationError) { local in
            result = Result { try readLocalPDF(local) }
        }
        guard coordinationError == nil, let result else { throw PCClientError.unreadablePDF }
        return try result.get()
    }

    private nonisolated static func readLocalPDF(_ url: URL) throws -> Data {
        do {
            let file = try FileHandle(forReadingFrom: url)
            defer { try? file.close() }
            var data = Data()
            let limit = PCClient.maxPDFBytes
            while let chunk = try file.read(upToCount: min(256 * 1024, limit + 1 - data.count)), !chunk.isEmpty {
                try Task.checkCancellation()
                data.append(chunk)
                guard data.count <= limit else { throw PCClientError.pdfTooLarge }
            }
            return data
        } catch is CancellationError {
            throw CancellationError()
        } catch let error as PCClientError {
            throw error
        } catch {
            throw PCClientError.unreadablePDF
        }
    }

    func toggleGradeIgnored(_ grade: GradeRow, address: String, token: String) async -> String? {
        guard !writing else { return PCClientError.writeInProgress.errorDescription }
        writing = true
        defer { writing = false }
        let nextIgnored = !(grade.ignored ?? false)
        do {
            try await PCClient.setGradeIgnored(course: grade.course, ignored: nextIgnored, address: address,
                                               token: token, transport: transport)
            await loadOverview(address: address, token: token, saved: nextIgnored ? "已忽略成绩" : "已恢复成绩")
            return nil
        } catch {
            return error.localizedDescription
        }
    }

    func createSchedule(_ input: ScheduleWriteInput, address: String, token: String) async -> String? {
        guard !writing else { return PCClientError.writeInProgress.errorDescription }
        writing = true
        defer { writing = false }
        do {
            _ = try await PCClient.createSchedule(input, address: address, token: token, transport: transport)
            await loadOverview(address: address, token: token, saved: "已新建日程")
            return nil
        } catch {
            return error.localizedDescription
        }
    }

    func updateSchedule(id: Int, _ input: ScheduleWriteInput, address: String, token: String) async -> String? {
        guard !writing else { return PCClientError.writeInProgress.errorDescription }
        writing = true
        defer { writing = false }
        do {
            _ = try await PCClient.updateSchedule(id: id, input, address: address, token: token, transport: transport)
            await loadOverview(address: address, token: token, saved: "已更新日程")
            return nil
        } catch {
            return error.localizedDescription
        }
    }

    func deleteSchedule(id: Int, address: String, token: String) async -> String? {
        guard !writing else { return PCClientError.writeInProgress.errorDescription }
        writing = true
        defer { writing = false }
        do {
            try await PCClient.deleteSchedule(id: id, address: address, token: token, transport: transport)
            await loadOverview(address: address, token: token, saved: "已删除日程")
            return nil
        } catch {
            return error.localizedDescription
        }
    }

    func exportICSFile(address: String, token: String) async throws -> URL {
        let data = try await PCClient.exportScheduleICS(address: address, token: token, transport: transport)
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("study-inbox-export", isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let fileURL = dir.appendingPathComponent("study-inbox-schedule.ics")
        try data.write(to: fileURL, options: .atomic)
        return fileURL
    }
}
