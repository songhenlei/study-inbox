import SwiftUI

final class AgentSessionCache {
    let url: URL

    init(url: URL) {
        self.url = url
    }

    static func defaultCache() -> AgentSessionCache? {
        guard let dir = try? FileManager.default.url(
            for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true
        ) else { return nil }
        return AgentSessionCache(url: dir.appendingPathComponent("agent_session.json"))
    }

    func load() -> [AgentChatMessage] {
        guard let data = try? Data(contentsOf: url),
              let messages = try? JSONDecoder().decode([AgentChatMessage].self, from: data) else {
            return []
        }
        return messages
    }

    func save(_ messages: [AgentChatMessage]) {
        do {
            try FileManager.default.createDirectory(
                at: url.deletingLastPathComponent(), withIntermediateDirectories: true
            )
            let data = try JSONEncoder().encode(messages)
            try data.write(to: url, options: .atomic)
        } catch {
            // Keep in-memory session even if disk write fails.
        }
    }
}

@MainActor
final class AgentModel: ObservableObject {
    @Published private(set) var config: AgentConfig
    @Published private(set) var messages: [AgentChatMessage]
    @Published private(set) var activePlan: PendingTaskPlan?
    @Published private(set) var busy = false
    @Published private(set) var errorMessage: String?

    private let configStore: AgentConfigStore
    private let sessionCache: AgentSessionCache?
    private let pendingPlans = PendingPlanStore()
    private let client: AgentClient

    init(
        configStore: AgentConfigStore = AgentConfigStore(),
        sessionCache: AgentSessionCache? = AgentSessionCache.defaultCache(),
        client: AgentClient = AgentClient()
    ) {
        self.configStore = configStore
        self.sessionCache = sessionCache
        self.client = client
        self.config = configStore.loadPublic()
        let history = sessionCache?.load() ?? []
        let secrets = configStore.redactionSecrets()
        self.messages = history.map { $0.redacted(secrets: secrets) }
        if messages != history { sessionCache?.save(messages) }
    }

    func saveConfig(baseURL: String, model: String, inputKey: String) -> String? {
        do {
            config = try configStore.save(baseURL: baseURL, model: model, inputKey: inputKey)
            errorMessage = nil
            return nil
        } catch {
            return error.localizedDescription
        }
    }

    func clearKey() {
        config = configStore.clearKey()
    }

    func clearConversation() {
        guard !busy else { return }
        messages = []
        activePlan = nil
        pendingPlans.clear()
        errorMessage = nil
        sessionCache?.save([])
    }

    func send(_ rawText: String, context: AgentToolContext) async {
        let text = rawText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, !busy else { return }
        guard config.isConfigured, let apiKey = configStore.readAPIKey(), !apiKey.isEmpty else {
            errorMessage = AgentError.notConfigured.errorDescription
            return
        }

        busy = true
        errorMessage = nil
        activePlan = nil
        pendingPlans.clear()
        let secrets = configStore.redactionSecrets(apiKey: apiKey)
        let sanitized = messages.map { $0.redacted(secrets: secrets) }
        if messages != sanitized { messages = sanitized }
        let priorHistory = messages
        let userMessage = AgentChatMessage(role: "user", content: text).redacted(secrets: secrets)
        messages.append(userMessage)
        sessionCache?.save(messages)

        defer { busy = false }

        do {
            let result = try await client.converse(
                userMessage: userMessage.content,
                history: priorHistory,
                config: config,
                apiKey: apiKey,
                context: context,
                redacting: secrets
            )
            let assistantMessage = AgentChatMessage(role: "assistant", content: result.reply)
            messages.append(assistantMessage)
            sessionCache?.save(messages)
            if let proposal = result.proposedPlan {
                activePlan = pendingPlans.insert(proposal)
            }
        } catch {
            guard !Task.isCancelled else { return }
            let safeError = AgentConfigValidator.redact(error.localizedDescription, secrets: secrets)
            errorMessage = safeError
        }
    }

    func confirmActivePlan(inbox: InboxModel) {
        guard let current = activePlan, !busy else { return }
        guard !inbox.busy else {
            errorMessage = "正在同步，请稍后确认"
            return
        }
        guard let plan = pendingPlans.take(id: current.id) else {
            activePlan = nil
            errorMessage = "预览已过期，请重新让助手生成预览"
            return
        }
        activePlan = nil
        do {
            try inbox.applyAgentPlan(plan)
            errorMessage = nil
            let confirmation = AgentChatMessage(role: "assistant", content: "已确认并应用 \(plan.items.count) 条本地任务变更。")
            messages.append(confirmation)
            sessionCache?.save(messages)
        } catch {
            let reason = AgentConfigValidator.redact(error.localizedDescription, secrets: configStore.redactionSecrets())
            errorMessage = "未应用变更。\(reason)"
        }
    }

    func cancelActivePlan() {
        guard let current = activePlan, !busy else { return }
        _ = pendingPlans.cancel(id: current.id)
        activePlan = nil
        let notice = AgentChatMessage(role: "assistant", content: "已取消该预览，本地任务未修改。")
        messages.append(notice)
        sessionCache?.save(messages)
    }
}
