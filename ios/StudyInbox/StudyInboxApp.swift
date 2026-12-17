import SwiftUI

@main
@MainActor
struct StudyInboxApp: App {
    @StateObject private var model: InboxModel
    @StateObject private var overview = OverviewModel()
    @StateObject private var agent = AgentModel()
    @Environment(\.scenePhase) private var phase

    init() {
        let model = InboxModel()
        _model = StateObject(wrappedValue: model)
        RefreshScheduler.register(model)
    }

    var body: some Scene {
        WindowGroup {
            InboxTabs(model: model, overview: overview, agent: agent)
                .task {
                    await model.start()
                    let address = UserDefaults.standard.string(forKey: "pcAddress") ?? ""
                    let token = UserDefaults.standard.string(forKey: "pcToken") ?? ""
                    if !address.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                        await overview.refresh(address: address, token: token)
                    }
                }
                .onChange(of: phase) { _, next in
                    if next == .active { model.reload() }
                    if next == .background { RefreshScheduler.schedule() }
                }
        }
    }
}

private struct InboxTabs: View {
    @ObservedObject var model: InboxModel
    @ObservedObject var overview: OverviewModel
    @ObservedObject var agent: AgentModel
    @AppStorage("pcAddress") private var address = ""
    @AppStorage("pcToken") private var token = ""
    @State private var login: Platform?
    @State private var clear: Platform?
    @State private var deleting: StudyTask?
    @State private var showingAgentSettings = false
    @State private var source = ""
    @State private var type = ""
    @State private var unfinished = true

    var body: some View {
        TabView {
            NavigationStack { taskList(ignored: false).navigationTitle("收件箱") }
                .tabItem { Label("收件箱", systemImage: "tray") }
            NavigationStack {
                MoreView(inbox: model, overview: overview, agent: agent)
                    .navigationTitle("更多")
            }
            .tabItem { Label("更多", systemImage: "ellipsis.circle") }
            NavigationStack { platforms.navigationTitle("平台") }
                .tabItem { Label("平台", systemImage: "square.grid.2x2") }
            NavigationStack { taskList(ignored: true).navigationTitle("已忽略") }
                .tabItem { Label("已忽略", systemImage: "archivebox") }
            NavigationStack {
                settings
                    .navigationTitle("设置")
                    .sheet(isPresented: $showingAgentSettings) {
                        AgentSettingsSheet(agent: agent)
                    }
            }
            .tabItem { Label("设置", systemImage: "gearshape") }
        }
        .sheet(item: $login) { platform in
            LoginView(platform: platform) { await model.recordLogin(platform) }
        }
        .confirmationDialog("清除平台登录？", isPresented: Binding(get: { clear != nil }, set: { if !$0 { clear = nil } }),
                            presenting: clear) { platform in
            Button("清除登录", role: .destructive) {
                Task { await model.clear(platform) }
            }
        }
        .alert("永久删除任务？", isPresented: Binding(get: { deleting != nil }, set: { if !$0 { deleting = nil } }),
               presenting: deleting) { task in
            Button("删除", role: .destructive) { model.edit(task, "delete") }
            Button("取消", role: .cancel) {}
        } message: { task in
            Text("「\(task.title)」将永久屏蔽。")
        }
    }

    private var platforms: some View {
        List {
            Section {
                Button {
                    Task { _ = await model.sync() }
                } label: {
                    HStack {
                        Text("同步已登录的平台")
                        if model.busy { ProgressView() }
                    }
                }
                .disabled(model.busy)
            }
            ForEach(Platform.allCases) { platform in
                Section(platform.label) {
                    Text(model.state.meta["state." + platform.id] ?? "未登录").font(.subheadline)
                    Button(model.loggedIn.contains(platform) ? "重新登录" : "登录") { login = platform }
                        .disabled(model.busy)
                    Button("清除登录", role: .destructive) { clear = platform }.disabled(model.busy)
                }
            }
        }
    }

    private var settings: some View {
        Form {
            Section("电脑设备同步") {
                TextField("电脑根地址", text: $address)
                    .keyboardType(.URL)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                SecureField("Agent Token", text: $token)
                    .textInputAutocapitalization(.never)
                Text("地址留空时仅保存到本机。").font(.footnote)
            }
            Section("内置 Agent（手机直连模型）") {
                LabeledContent("状态", value: agent.config.isConfigured ? "已配置（\(agent.config.model)）" : "未配置")
                Button("配置模型与 API Key") {
                    showingAgentSettings = true
                }
            }
            Section("电脑总览缓存") {
                if let cachedAt = overview.cachedAt {
                    LabeledContent("上次获取", value: cachedAt.replacingOccurrences(of: "T", with: " "))
                }
                if let rev = overview.overview?.revision {
                    LabeledContent("总览版本", value: String(rev))
                }
                Button {
                    Task { await overview.refresh(address: address, token: token) }
                } label: {
                    HStack {
                        Text("刷新日程/成绩/网课总览")
                        if overview.loading { ProgressView() }
                    }
                }
                .disabled(overview.loading || address.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
            Section("本地数据库") {
                LabeledContent("数据库", value: model.databasePath)
                LabeledContent("任务数", value: String(model.state.tasks.count))
                LabeledContent("待推送操作", value: String(model.state.pending.count))
                if let revision = model.state.meta["revision"] {
                    LabeledContent("电脑版本", value: revision)
                }
                if !model.message.isEmpty { Text(model.message) }
            }
        }
    }

    private func visible(ignored: Bool) -> [StudyTask] {
        let now = TaskRules.clock()
        return model.state.tasks.values.filter { task in
            guard (model.state.ignored[task.id] != nil) == ignored else { return false }
            if ignored { return true }
            if !source.isEmpty && task.source != source { return false }
            if !type.isEmpty && task.type != type { return false }
            if unfinished && task.type != "exam" {
                if task.status == "done" { return false }
                if task.type == "homework", let due = task.due_at, due < now { return false }
            }
            return true
        }.sorted { ($0.due_at ?? "~", $0.title, $0.id) < ($1.due_at ?? "~", $1.title, $1.id) }
    }

    private func taskList(ignored: Bool) -> some View {
        let items = visible(ignored: ignored)
        return List {
            if !ignored {
                Section {
                    Toggle("仅显示未完成", isOn: $unfinished)
                    Picker("平台", selection: $source) {
                        Text("全部").tag("")
                        ForEach(Platform.allCases) { Text($0.label).tag($0.id) }
                        Text("手动").tag("manual")
                    }
                    Picker("类型", selection: $type) {
                        Text("全部").tag("")
                        ForEach(["homework", "exam", "notice", "course"], id: \.self) { Text(typeLabel($0)).tag($0) }
                    }
                }
            }
            if !model.message.isEmpty { Text(model.message).foregroundStyle(.secondary) }
            if items.isEmpty { Text(ignored ? "暂无已忽略任务" : "暂无符合条件的任务").foregroundStyle(.secondary) }
            ForEach(items) { task in
                NavigationLink {
                    detail(task)
                } label: {
                    VStack(alignment: .leading, spacing: 5) {
                        Text(task.title)
                        Text([sourceLabel(task.source), typeLabel(task.type), task.course, task.due_at]
                            .compactMap { $0 }.joined(separator: " · "))
                            .font(.footnote).foregroundStyle(.secondary)
                    }
                }
                .swipeActions {
                    Button("删除", role: .destructive) { deleting = task }.disabled(model.busy)
                    Button(ignored ? "恢复" : "忽略") { model.edit(task, ignored ? "unignore" : "ignore") }
                        .tint(.orange).disabled(model.busy)
                }
            }
        }
        .refreshable { if ignored { model.reload() } else { _ = await model.sync() } }
    }

    private func detail(_ original: StudyTask) -> some View {
        let task = model.state.tasks[original.id] ?? original
        let ignored = model.state.ignored[task.id] != nil
        let exists = model.state.tasks[task.id] != nil
        return List {
            Section {
                Text(task.title).font(.headline)
                LabeledContent("平台", value: sourceLabel(task.source))
                LabeledContent("类型", value: typeLabel(task.type))
                LabeledContent("状态", value: ["todo": "待处理", "done": "已完成", "unknown": "未知"][task.status] ?? task.status)
                if let course = task.course { LabeledContent("课程", value: course) }
                if let start = task.start_at { LabeledContent("开始", value: start) }
                if let due = task.due_at ?? task.due_date_hint { LabeledContent("截止", value: due) }
                if let raw = task.url, let url = URL(string: raw), ["https", "http"].contains(url.scheme ?? "") {
                    Link("打开原平台", destination: url)
                }
            }
            if exists {
                Section {
                    Button(task.status == "done" ? "标为待处理" : "标为完成") {
                        model.edit(task, "status", status: task.status == "done" ? "todo" : "done")
                    }
                    Button(ignored ? "恢复任务" : "忽略任务") { model.edit(task, ignored ? "unignore" : "ignore") }
                    Button("删除任务", role: .destructive) { deleting = task }
                }.disabled(model.busy)
            }
        }.navigationTitle("任务详情").navigationBarTitleDisplayMode(.inline)
    }

    private func typeLabel(_ type: String) -> String {
        ["homework": "作业", "exam": "考试", "notice": "通知", "course": "课程"][type] ?? type
    }

    private func sourceLabel(_ source: String) -> String {
        if source == "manual" { return "手动" }
        return Platform(rawValue: source)?.label ?? source
    }
}
