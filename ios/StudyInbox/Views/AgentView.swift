import SwiftUI
import UIKit

struct AgentView: View {
    @ObservedObject var agent: AgentModel
    @ObservedObject var inbox: InboxModel
    @ObservedObject var overview: OverviewModel

    @AppStorage("pcAddress") private var address = ""
    @AppStorage("pcToken") private var token = ""
    @State private var showingSchedule = false
    @State private var missingConnection = false
    @State private var draft = ""
    @State private var showingConfig = false
    @State private var confirmClear = false

    var body: some View {
        VStack(spacing: 0) {
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 12) {
                        if agent.messages.isEmpty {
                            emptyGuide
                        }

                        ForEach(agent.messages) { msg in
                            messageBubble(msg)
                                .id(msg.id)
                        }

                        if let plan = agent.activePlan {
                            pendingPlanCard(plan)
                                .id("active-plan")
                        }

                        if agent.busy {
                            HStack(spacing: 8) {
                                ProgressView()
                                Text("正在整理…")
                                    .font(.footnote)
                                    .foregroundStyle(.secondary)
                            }
                            .padding(.vertical, 6)
                            .id("busy-indicator")
                        }

                        if let err = agent.errorMessage, !err.isEmpty {
                            Label(err, systemImage: "exclamationmark.triangle.fill")
                                .font(.footnote)
                                .foregroundStyle(.red)
                                .padding(10)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .background(Color.red.opacity(0.08), in: RoundedRectangle(cornerRadius: 10))
                                .id("error-banner")
                        }
                    }
                    .padding()
                }
                .onChange(of: agent.messages.count, initial: true) { _, _ in
                    scrollToBottom(proxy: proxy)
                }
                .onChange(of: agent.errorMessage) { _, message in
                    if message != nil { proxy.scrollTo("error-banner", anchor: .bottom) }
                }
                .onChange(of: agent.activePlan?.id) { _, _ in
                    scrollToBottom(proxy: proxy)
                }
            }

            Divider()
            inputBar
        }
        .background(StudyStyle.page)
        .navigationTitle("Agent")
        .navigationBarTitleDisplayMode(.large)
        .toolbarBackground(StudyStyle.page, for: .navigationBar)
        .toolbar {
            ToolbarItemGroup(placement: .topBarTrailing) {
                Button {
                    showingConfig = true
                } label: {
                    Image(systemName: "gearshape").accessibilityLabel("设置")
                }
                Button {
                    if agent.messages.isEmpty && agent.activePlan == nil {
                        agent.clearConversation()
                        draft = ""
                    } else {
                        confirmClear = true
                    }
                } label: {
                    Image(systemName: "square.and.pencil").accessibilityLabel("新对话")
                }
                .disabled(agent.busy)
            }
        }
        .sheet(isPresented: $showingConfig) {
            AgentSettingsSheet(agent: agent)
        }
        .sheet(isPresented: $showingSchedule) {
            ScheduleEditorSheet(
                event: nil,
                defaultDate: TermScheduleLogic.calendar.date(byAdding: .day, value: 1, to: Date()) ?? Date(),
                defaultHour: 14,
                isOffline: overview.isOffline || address.isEmpty,
                onSave: { input in
                    await overview.createSchedule(input, address: address, token: token)
                },
                onDelete: nil
            )
        }
        .alert("请先在设置 → 连接电脑填写电脑地址", isPresented: $missingConnection) {
            Button("确定", role: .cancel) {}
        }
        .confirmationDialog("开始新对话？", isPresented: $confirmClear) {
            Button("清空当前对话", role: .destructive) {
                agent.clearConversation()
                draft = ""
            }
        } message: {
            Text("将清空本地保存的对话记录与未确认预览，不会删除任务。")
        }
    }

    private var emptyGuide: some View {
        VStack(alignment: .leading, spacing: 16) {
            Image(systemName: "sparkles")
                .font(.title)
                .foregroundStyle(StudyStyle.blue)
            Text("有什么我可以帮你整理的？")
                .font(.title2.bold())
                .foregroundStyle(StudyStyle.ink)
                .lineLimit(2)
            suggestionButton("帮我看看这周还有什么作业", icon: "checklist")
            suggestionButton("新建一条明天下午的日程", icon: "calendar.badge.plus", schedule: true)
            suggestionButton("整理一下我最近的考试安排", icon: "clock")
        }
        .studyCard()
    }

    private func suggestionButton(_ text: String, icon: String, schedule: Bool = false) -> some View {
        Button {
            if schedule {
                // The model can only read schedules. Let the user create one in the native editor.
                if address.isEmpty { missingConnection = true } else { showingSchedule = true }
            } else {
                draft = text
            }
        } label: {
            Label(text, systemImage: icon)
                .font(.subheadline)
                .multilineTextAlignment(.leading)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(12)
                .background(StudyStyle.page, in: RoundedRectangle(cornerRadius: 12))
        }
    }

    private func messageBubble(_ msg: AgentChatMessage) -> some View {
        let isUser = msg.role == "user"
        return HStack {
            if isUser { Spacer(minLength: 40) }
            VStack(alignment: isUser ? .trailing : .leading, spacing: 4) {
                Text(msg.content)
                    .font(.body)
                    .foregroundStyle(isUser ? Color.white : StudyStyle.ink)
                    .textSelection(.enabled)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 9)
            .background(
                isUser ? StudyStyle.blue : StudyStyle.card,
                in: RoundedRectangle(cornerRadius: 20)
            )
            if !isUser { Spacer(minLength: 40) }
        }
    }

    private func pendingPlanCard(_ plan: PendingTaskPlan) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Label("请确认更改", systemImage: "checkmark.shield")
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(Color.accentColor)
                Spacer()
                Text("10 分钟内有效")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }

            Text(plan.summary)
                .font(.footnote)
                .foregroundStyle(.secondary)

            ForEach(plan.items) { item in
                VStack(alignment: .leading, spacing: 2) {
                    Text("• \(item.label)")
                        .font(.subheadline.weight(.medium))
                    if !item.detail.isEmpty {
                        Text(item.detail)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
                .padding(.vertical, 2)
            }

            if plan.syncOverwriteRisk {
                Label("下次同步可能覆盖平台字段。平台任务的状态、忽略和删除会同步到已连接的电脑。", systemImage: "exclamationmark.circle")
                    .font(.caption)
                    .foregroundStyle(.orange)
            }

            HStack(spacing: 12) {
                Button("确认应用") {
                    agent.confirmActivePlan(inbox: inbox)
                }
                .buttonStyle(StudyButtonStyle(primary: true))
                .disabled(agent.busy || inbox.busy)

                Button("取消", role: .cancel) {
                    agent.cancelActivePlan()
                }
                .buttonStyle(StudyButtonStyle())
                .disabled(agent.busy)
            }
            .padding(.top, 2)
        }
        .studyCard()
    }

    private var inputBar: some View {
        HStack(alignment: .bottom, spacing: 8) {
            TextField("向 Agent 提问…", text: $draft, axis: .vertical)
                .lineLimit(1...4)
                .textFieldStyle(.roundedBorder)
                .disabled(agent.busy)

            Button {
                guard agent.config.isConfigured else {
                    showingConfig = true
                    return
                }
                let text = draft
                draft = ""
                Task {
                    await agent.send(text, context: AgentToolContext(taskState: inbox.state, cachedOverview: overview.cached))
                }
            } label: {
                if !agent.config.isConfigured {
                    Text("设置模型").font(.subheadline.weight(.semibold))
                } else {
                    Image(systemName: "arrow.up.circle.fill")
                        .font(.title2)
                        .accessibilityLabel("发送")
                }
            }
            .disabled(agent.busy || (agent.config.isConfigured && draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty))
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .background(Color(uiColor: .systemBackground))
    }

    private func scrollToBottom(proxy: ScrollViewProxy) {
        withAnimation(.easeOut(duration: 0.2)) {
            if agent.activePlan != nil {
                proxy.scrollTo("active-plan", anchor: .bottom)
            } else if let last = agent.messages.last {
                proxy.scrollTo(last.id, anchor: .bottom)
            }
        }
    }
}

struct AgentSettingsSheet: View {
    @ObservedObject var agent: AgentModel
    @Environment(\.dismiss) private var dismiss

    @State private var baseURL: String
    @State private var model: String
    @State private var apiKey = ""
    @State private var errorText: String?

    init(agent: AgentModel) {
        self.agent = agent
        _baseURL = State(initialValue: agent.config.baseURL)
        _model = State(initialValue: agent.config.model)
    }

    var body: some View {
        NavigationStack {
            Form {
                Section("OpenAI 兼容模型") {
                    TextField("服务地址（如 https://api.deepseek.com/v1）", text: $baseURL)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    TextField("模型名称（如 deepseek-chat）", text: $model)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    SecureField(agent.config.keySaved ? "同一服务留空保留 API Key" : "API Key", text: $apiKey)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                }

                Section {
                    if agent.config.keySaved {
                        Label("API Key 已保存在这台 iPhone 上", systemImage: "checkmark.seal.fill")
                            .font(.footnote)
                            .foregroundStyle(.green)
                        Button("清除已保存的 API Key", role: .destructive) {
                            agent.clearKey()
                            apiKey = ""
                        }
                    } else {
                        Text("API Key 仅保存在这台 iPhone 上。对话会发给你选择的模型服务。")
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                    }
                }

                if let errorText {
                    Section {
                        Text(errorText)
                            .font(.footnote)
                            .foregroundStyle(.red)
                    }
                }
            }
            .navigationTitle("Agent 模型")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("保存") {
                        if let err = agent.saveConfig(baseURL: baseURL, model: model, inputKey: apiKey) {
                            errorText = err
                        } else {
                            apiKey = ""
                            dismiss()
                        }
                    }
                }
            }
        }
    }
}
