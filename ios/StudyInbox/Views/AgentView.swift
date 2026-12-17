import SwiftUI
import UIKit

struct AgentView: View {
    @ObservedObject var agent: AgentModel
    @ObservedObject var inbox: InboxModel
    @ObservedObject var overview: OverviewModel

    @State private var draft = ""
    @State private var showingConfig = false
    @State private var confirmClear = false

    var body: some View {
        VStack(spacing: 0) {
            if !agent.config.isConfigured {
                HStack(spacing: 8) {
                    Image(systemName: "key.fill")
                        .foregroundStyle(.orange)
                    Text("尚未配置模型。请点击右上角配置 Base URL、模型和 API Key。")
                        .font(.footnote)
                    Spacer()
                    Button("去配置") { showingConfig = true }
                        .font(.footnote.weight(.medium))
                }
                .padding(.horizontal)
                .padding(.vertical, 8)
                .background(Color.orange.opacity(0.12))
            }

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
                                Text("正在思考并检查本地任务…")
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
                .onChange(of: agent.messages.count) { _, _ in
                    scrollToBottom(proxy: proxy)
                }
                .onChange(of: agent.activePlan?.id) { _, _ in
                    scrollToBottom(proxy: proxy)
                }
            }

            Divider()
            inputBar
        }
        .navigationTitle("内置 Agent")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItemGroup(placement: .topBarTrailing) {
                Button {
                    showingConfig = true
                } label: {
                    Image(systemName: "slider.horizontal.3")
                }
                Button {
                    if agent.messages.isEmpty && agent.activePlan == nil {
                        agent.clearConversation()
                    } else {
                        confirmClear = true
                    }
                } label: {
                    Image(systemName: "square.and.pencil")
                }
                .disabled(agent.busy)
            }
        }
        .sheet(isPresented: $showingConfig) {
            AgentSettingsSheet(agent: agent)
        }
        .confirmationDialog("开始新对话？", isPresented: $confirmClear) {
            Button("清空当前对话", role: .destructive) {
                agent.clearConversation()
            }
        } message: {
            Text("将清空本地保存的对话记录与未确认预览，不会删除任务。")
        }
    }

    private var emptyGuide: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("手机端直连模型助手")
                .font(.headline)
            Text("可读取本机任务和电脑总览缓存，支持通过「预览 → 确认」修改本机任务（新增/更新/忽略/删除）。日程与课表仅作只读参考，如需修改请使用电脑端完整视图。")
                .font(.footnote)
                .foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 6) {
                suggestionButton("帮我添加一个周五 23:59 截止的高数作业")
                suggestionButton("我本周还有哪些未完成的作业和考试？")
            }
            .padding(.top, 4)
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color(uiColor: .secondarySystemGroupedBackground), in: RoundedRectangle(cornerRadius: 12))
    }

    private func suggestionButton(_ text: String) -> some View {
        Button {
            draft = text
        } label: {
            Text("“\(text)”")
                .font(.footnote)
                .multilineTextAlignment(.leading)
        }
        .buttonStyle(.bordered)
    }

    private func messageBubble(_ msg: AgentChatMessage) -> some View {
        let isUser = msg.role == "user"
        return HStack {
            if isUser { Spacer(minLength: 40) }
            VStack(alignment: isUser ? .trailing : .leading, spacing: 4) {
                Text(msg.content)
                    .font(.body)
                    .foregroundStyle(isUser ? .white : .primary)
                    .textSelection(.enabled)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 9)
            .background(
                isUser ? Color.accentColor : Color(uiColor: .secondarySystemGroupedBackground),
                in: RoundedRectangle(cornerRadius: 14)
            )
            if !isUser { Spacer(minLength: 40) }
        }
    }

    private func pendingPlanCard(_ plan: PendingTaskPlan) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Label("待确认变更预览", systemImage: "checkmark.shield")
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
                Label("包含非手动平台任务，下次平台同步可能覆盖部分字段。", systemImage: "exclamationmark.circle")
                    .font(.caption)
                    .foregroundStyle(.orange)
            }

            HStack(spacing: 12) {
                Button("确认应用") {
                    agent.confirmActivePlan(inbox: inbox)
                }
                .buttonStyle(.borderedProminent)
                .disabled(agent.busy)

                Button("取消", role: .cancel) {
                    agent.cancelActivePlan()
                }
                .buttonStyle(.bordered)
                .disabled(agent.busy)
            }
            .padding(.top, 2)
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.accentColor.opacity(0.08), in: RoundedRectangle(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .strokeBorder(Color.accentColor.opacity(0.35), lineWidth: 1)
        )
    }

    private var inputBar: some View {
        HStack(alignment: .bottom, spacing: 8) {
            TextField("向助手提问或添加任务…", text: $draft, axis: .vertical)
                .lineLimit(1...4)
                .textFieldStyle(.roundedBorder)
                .disabled(agent.busy)

            Button {
                let text = draft
                draft = ""
                Task {
                    await agent.send(text, inbox: inbox, overview: overview)
                }
            } label: {
                Image(systemName: "arrow.up.circle.fill")
                    .font(.title2)
            }
            .disabled(agent.busy || draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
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
                Section("OpenAI 兼容模型（手机直连）") {
                    TextField("Base URL（如 https://api.deepseek.com/v1）", text: $baseURL)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    TextField("模型名称（如 deepseek-chat）", text: $model)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    SecureField(agent.config.keySaved ? "API Key 已保存（留空保持不变）" : "API Key", text: $apiKey)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                }

                Section {
                    if agent.config.keySaved {
                        Label("API Key 已安全保存在本机 Keychain，界面不会回显。", systemImage: "checkmark.seal.fill")
                            .font(.footnote)
                            .foregroundStyle(.green)
                        Button("清除已保存的 API Key", role: .destructive) {
                            agent.clearKey()
                            apiKey = ""
                        }
                    } else {
                        Text("Key 仅保存在你的 iPhone Keychain 中，请求由手机直接发往你填写的模型服务，不经过电脑端。")
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                    }
                    if AgentConfigValidator.shouldUseLowReasoningEffort(baseURL: baseURL, model: model) {
                        Text("已识别 DeepSeek 模型，请求将自动附加 reasoning_effort=low 以提升响应速度。")
                            .font(.caption)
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
            .navigationTitle("内置 Agent 配置")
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
