import SwiftUI

struct SettingsView: View {
    @ObservedObject var model: InboxModel
    @ObservedObject var overview: OverviewModel
    @ObservedObject var agent: AgentModel
    @State private var login: Platform?
    @State private var clear: Platform?
    @State private var reopenLogin = false
    @State private var loginError = false
    @State private var showingConfig = false
    @State private var showingWeb = false
    @AppStorage("pcAddress") private var address = ""
    @AppStorage("pcToken") private var token = ""
    @State private var draftAddress = UserDefaults.standard.string(forKey: "pcAddress") ?? ""
    @State private var draftToken = UserDefaults.standard.string(forKey: "pcToken") ?? ""
    @State private var connectionResult: String?
    @State private var checking = false

    private var ignoredCount: Int {
        model.state.ignored.keys.filter { model.state.tasks[$0] != nil }.count
    }

    var body: some View {
        StudyPage("设置") {
            platforms
            StudySection("管理") {
                NavigationLink {
                    IgnoredTasksView(model: model)
                } label: {
                    HStack {
                        Label("已忽略 (\(ignoredCount))", systemImage: "eye.slash")
                        Spacer()
                        chevron
                    }
                }
            }
            connection
            StudySection("Agent 模型") {
                HStack {
                    Text(agent.config.isConfigured ? "已配置 · \(agent.config.model)" : "未配置")
                        .font(.subheadline)
                        .lineLimit(2)
                    Spacer()
                    Button("配置") { showingConfig = true }
                        .buttonStyle(StudyButtonStyle())
                }
            }
            NavigationLink {
                AdvancedInfoView(model: model, overview: overview)
            } label: {
                HStack {
                    Label("高级信息", systemImage: "info.circle")
                    Spacer()
                    chevron
                }
                .studyCard()
            }
            HStack(spacing: 8) {
                Image(decorative: "CourseSail")
                    .resizable()
                    .frame(width: 24, height: 24)
                Text("课帆 CourseSail")
                    .font(.footnote.weight(.medium))
                    .foregroundStyle(.secondary)
            }
            .frame(maxWidth: .infinity)
        }
        .scrollDismissesKeyboard(.interactively)
        .sheet(item: $login) { platform in
            LoginView(platform: platform) {
                if await model.recordLogin(platform) {
                    Task { await model.syncAll(overview: overview) }
                } else {
                    loginError = true
                }
            }
        }
        .sheet(isPresented: $showingConfig) { AgentSettingsSheet(agent: agent) }
        .fullScreenCover(isPresented: $showingWeb) { PCWebView() }
        .confirmationDialog(reopenLogin ? "清除旧登录并重新登录？" : "清除平台登录？", isPresented: Binding(
            get: { clear != nil }, set: { if !$0 { clear = nil } }
        ), titleVisibility: .visible, presenting: clear) { platform in
            Button(reopenLogin ? "清除并重新登录\(platform.label)" : "清除\(platform.label)登录", role: .destructive) {
                Task {
                    if await model.clear(platform), reopenLogin { login = platform }
                }
            }
        }
    }

    private var chevron: some View {
        Image(systemName: "chevron.right")
            .font(.caption.weight(.semibold))
            .foregroundStyle(StudyStyle.secondary)
    }

    private var platforms: some View {
        StudySection("平台") {
            HStack(spacing: 10) {
                Text("登录后自动同步任务，查看成绩需连接电脑")
                    .font(.footnote)
                    .foregroundStyle(StudyStyle.secondary)
                    .lineLimit(2)
                Spacer(minLength: 0)
                SyncAllButton(model: model, overview: overview)
            }
            if loginError {
                Text("无法保存登录信息，请重新登录")
                    .font(.footnote)
                    .foregroundStyle(StudyStyle.red)
            }
            ForEach(Platform.allCases) { platform in
                Divider().overlay(StudyStyle.separator)
                platformRow(platform)
            }
        }
    }

    private func platformRow(_ platform: Platform) -> some View {
        let loggedIn = model.loggedIn.contains(platform)
        let issue = model.issue(for: platform)
        let status = issue == nil ? (loggedIn ? "已登录" : "未登录") : "同步失败"
        return HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 5) {
                Text(platform.label).font(.subheadline.weight(.semibold)).foregroundStyle(StudyStyle.ink)
                HStack(spacing: 5) {
                    Circle()
                        .fill(issue != nil ? StudyStyle.orange : loggedIn ? StudyStyle.green : StudyStyle.secondary)
                        .frame(width: 7, height: 7)
                    Text(status).font(.caption).foregroundStyle(StudyStyle.secondary)
                }
                if let issue {
                    Text(issue).font(.caption).foregroundStyle(StudyStyle.ink)
                }
            }
            Spacer(minLength: 0)
            Button(loggedIn ? "重新登录" : "登录") {
                loginError = false
                if loggedIn && platform == .yuketang {
                    reopenLogin = true
                    clear = platform
                } else {
                    login = platform
                }
            }
            .buttonStyle(StudyButtonStyle())
            Menu {
                Button("清除登录", role: .destructive) {
                    reopenLogin = false
                    clear = platform
                }
            } label: {
                Image(systemName: "ellipsis").frame(width: 30, height: 36)
            }
            .accessibilityLabel("\(platform.label)登录选项")
            .disabled(!loggedIn)
        }
        .disabled(model.busy)
    }

    private var connection: some View {
        StudySection("连接电脑（可选）") {
            VStack(alignment: .leading, spacing: 6) {
                Text("电脑地址").font(.subheadline)
                TextField("http://192.168.1.8:8789", text: $draftAddress)
                    .keyboardType(.URL)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                Divider()
                Text("同步令牌").font(.subheadline)
                SecureField("填写同步令牌", text: $draftToken)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
            }
            .disabled(checking)
            .onChange(of: draftAddress) { _, _ in connectionResult = nil }
            .onChange(of: draftToken) { _, _ in connectionResult = nil }
            Divider()
            HStack(spacing: 10) {
                Button("保存并测试") { Task { await connect(save: true) } }
                    .buttonStyle(StudyButtonStyle(primary: true))
                Button("刷新数据") { Task { await connect(save: false) } }
                    .buttonStyle(StudyButtonStyle())
                    .accessibilityHint("刷新日程表、课程成绩和网课")
                    .disabled(address.isEmpty || address != draftAddress || token != draftToken)
                if checking { ProgressView() }
            }
            .disabled(checking || overview.loading || overview.writing || model.busy)
            if let connectionResult {
                Text(connectionResult)
                    .font(.footnote)
                    .foregroundStyle(StudyStyle.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Divider()
            Button { showingWeb = true } label: {
                HStack {
                    Label("电脑版（备用）", systemImage: "safari")
                    Spacer()
                    chevron
                }
            }
        }
    }

    @MainActor
    private func connect(save: Bool) async {
        checking = true
        defer { checking = false }
        if save {
            let trimmed = draftAddress.trimmingCharacters(in: .whitespacesAndNewlines)
            let secret = draftToken.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty {
                do { _ = try PCClient.rootURL(from: trimmed) }
                catch { connectionResult = error.localizedDescription; return }
            }
            address = trimmed
            token = trimmed.isEmpty ? "" : secret
            draftAddress = address
            draftToken = token
        }
        connectionResult = nil
        await overview.refresh(address: address, token: token, force: true)
        if address.isEmpty {
            connectionResult = "已断开电脑连接"
        } else {
            connectionResult = overview.errorMessage ?? (save ? "已连接电脑" : "日程表、课程成绩和网课已更新")
        }
    }
}

private struct AdvancedInfoView: View {
    @ObservedObject var model: InboxModel
    @ObservedObject var overview: OverviewModel

    var body: some View {
        StudyPage("高级信息") {
            StudySection("本地数据") {
                LabeledContent("本地数据", value: "\(model.state.tasks.count) 条")
                LabeledContent("数据版本", value: overview.overview.map { String($0.revision) } ?? model.state.meta["revision"] ?? "—")
                LabeledContent("待同步操作", value: String(model.state.pending.count))
                if let cachedAt = overview.cachedAt {
                    LabeledContent("上次刷新", value: cachedAt.replacingOccurrences(of: "T", with: " "))
                }
                Divider()
                Text("数据库路径").font(.footnote)
                Text(model.databasePath)
                    .font(.caption)
                    .textSelection(.enabled)
            }
            StudySection("诊断") {
                if !model.message.isEmpty { Text(model.message) }
                if let message = overview.errorMessage { Text(message) }
                ForEach(Platform.allCases) { platform in
                    LabeledContent(platform.label, value: model.state.meta["state." + platform.id] ?? "未登录")
                }
            }
        }
        .font(.subheadline)
    }
}
