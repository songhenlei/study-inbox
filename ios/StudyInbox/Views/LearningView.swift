import SwiftUI

struct SyncAllButton: View {
    @ObservedObject var model: InboxModel
    @ObservedObject var overview: OverviewModel
    @State private var syncing = false

    var body: some View {
        Button {
            Task {
                syncing = true
                await model.syncAll(overview: overview)
                syncing = false
            }
        } label: {
            HStack(spacing: 5) {
                if model.busy || syncing {
                    ProgressView().controlSize(.small).tint(.white)
                }
                Text("全部同步")
            }
        }
        .buttonStyle(StudyButtonStyle(primary: true))
        .disabled(model.busy || syncing || overview.writing)
    }
}

struct LearningView: View {
    @ObservedObject var model: InboxModel
    @ObservedObject var overview: OverviewModel
    @AppStorage("pcAddress") private var address = ""
    @AppStorage("pcToken") private var token = ""
    @State private var category = StudyCategory.homework
    @State private var filter = StudyFilter.unfinished
    @State private var showDone = false
    @State private var expanded = false

    var body: some View {
        TimelineView(.periodic(from: .now, by: 60)) { context in
            let feed = StudyFeed(state: model.state, online: overview.overview?.online_courses?.courses ?? [],
                                 now: context.date)
            StudyPage("学习") {
                syncStatus(now: context.date)
                StudySegments(options: StudyCategory.allCases, selection: $category, label: { $0.rawValue }) { tab in
                    switch tab {
                    case .homework: return feed.homework.filter { $0.matches(.all, showDone: showDone) }.count
                    case .exams: return feed.exams.filter { !$0.done }.count
                    case .online: return feed.courses.count + feed.localCourses.count
                    }
                }
                if category == .online {
                    OnlineCoursesView(overview: overview, model: model, courses: feed.courses,
                                      hasLocalCourses: !feed.localCourses.isEmpty)
                    ForEach(feed.localCourses) { item in
                        TaskCard(model: model, item: item, now: context.date, ignored: false)
                    }
                } else {
                    taskSection(category == .exams ? feed.exams : feed.homework, now: context.date)
                }
            }
            .refreshable {
                if category == .online {
                    await overview.refresh(address: address, token: token)
                } else {
                    await model.syncAll(overview: overview)
                }
            }
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    SyncAllButton(model: model, overview: overview)
                }
            }
        }
    }

    @ViewBuilder
    private func taskSection(_ items: [StudyItem], now: Date) -> some View {
        let visible = items.filter { $0.matches(filter, showDone: showDone) }
        StudySegments(options: StudyFilter.allCases, selection: $filter, label: { $0.rawValue }) { option in
            items.filter { $0.matches(option, showDone: showDone) }.count
        }
        .onChange(of: filter) { _, option in
            if option == .unfinished || (category == .exams && option == .week) { showDone = false }
        }
        .onChange(of: category) { _, tab in
            if tab == .exams && filter == .week { showDone = false }
        }
        let doneLabel = category == .exams ? "显示已考完" : "显示已完成"
        Toggle("\(doneLabel) (\(items.filter { $0.done }.count))", isOn: $showDone)
            .font(.footnote.weight(.medium))
            .foregroundStyle(StudyStyle.secondary)
            .padding(.horizontal, 6)
            .onChange(of: showDone) { _, enabled in
                if enabled && (filter == .unfinished || (category == .exams && filter == .week)) { filter = .all }
            }
        Divider().overlay(StudyStyle.separator)
        if visible.isEmpty {
            ContentUnavailableView("暂无符合条件的\(category.rawValue)", systemImage: "checkmark.circle")
                .studyCard()
        }
        ForEach(visible) { item in
            TaskCard(model: model, item: item, now: now, ignored: false)
        }
    }

    private func syncStatus(now: Date) -> some View {
        let failed = Platform.allCases.filter { model.issue(for: $0) != nil }
        let pcError = address.isEmpty ? nil : overview.errorMessage
        let hasError = !failed.isEmpty || pcError != nil || !model.message.isEmpty
        return VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                if model.busy {
                    Text("同步中…").foregroundStyle(StudyStyle.blue)
                } else if model.loggedIn.isEmpty {
                    Text("在设置中登录平台后即可同步")
                } else if let last = model.lastSync {
                    if !hasError || failed.count < model.loggedIn.count {
                        Text("已同步").foregroundStyle(StudyStyle.green)
                        Text("·")
                    }
                    let minutes = max(0, Int(now.timeIntervalSince(last) / 60))
                    Text(minutes == 0 ? "最后同步 刚刚" : "最后同步 \(minutes) 分钟前")
                } else if !hasError {
                    Text("等待同步")
                }
            }
            if hasError {
                DisclosureGroup("同步失败 · \(expanded ? "收起" : "展开查看")", isExpanded: $expanded) {
                    VStack(alignment: .leading, spacing: 5) {
                        ForEach(failed) { platform in
                            Text("\(platform.label) · \(model.issue(for: platform) ?? "同步失败")")
                        }
                        if let pcError { Text("电脑 · \(pcError)") }
                        if !model.message.isEmpty { Text("本地数据读写失败，请查看高级信息") }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.top, 6)
                }
                .tint(StudyStyle.secondary)
            }
        }
        .font(.footnote)
        .foregroundStyle(StudyStyle.secondary)
        .padding(.horizontal, 5)
    }
}

struct IgnoredTasksView: View {
    @ObservedObject var model: InboxModel

    var body: some View {
        let now = Date()
        let items = StudyFeed.ignored(model.state, now: now)
        StudyPage("已忽略") {
            if items.isEmpty {
                ContentUnavailableView("暂无已忽略任务", systemImage: "eye.slash")
                    .studyCard()
            }
            ForEach(items) { item in
                TaskCard(model: model, item: item, now: now, ignored: true)
            }
        }
        .refreshable { await MainActor.run { model.reload() } }
    }
}

private struct TaskCard: View {
    @ObservedObject var model: InboxModel
    let item: StudyItem
    let now: Date
    let ignored: Bool
    @State private var deleting = false

    private var task: StudyTask { item.task }
    private var course: String {
        if let name = task.course, !name.isEmpty { return name }
        return "未分类"
    }

    var body: some View {
        // Native horizontal scrolling reveals actions without taking over the vertical refresh gesture.
        ScrollView(.horizontal) {
            HStack(spacing: 8) {
                card.containerRelativeFrame(.horizontal)
                HStack(spacing: 6) {
                    Button(ignored ? "恢复" : "忽略") { toggleIgnore() }
                        .tint(StudyStyle.orange)
                    Button("删除", role: .destructive) { deleting = true }
                        .tint(StudyStyle.red)
                }
                .buttonStyle(.borderedProminent)
                .disabled(model.busy)
            }
            .scrollTargetLayout()
        }
        .scrollIndicators(.hidden)
        .scrollTargetBehavior(.viewAligned)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .confirmTaskDeletion(model: model, task: task, deleting: $deleting)
    }

    private var card: some View {
        VStack(alignment: .leading, spacing: 10) {
            NavigationLink {
                TaskDetailView(model: model, original: task)
            } label: {
                VStack(alignment: .leading, spacing: 7) {
                    HStack(spacing: 7) {
                        Circle().fill(StudyStyle.courseColor(course)).frame(width: 7, height: 7)
                        Text(course)
                            .font(.footnote.weight(.semibold))
                            .foregroundStyle(StudyStyle.courseColor(course))
                            .lineLimit(1)
                        Text(task.typeLabel)
                            .font(.caption2.weight(.semibold))
                            .padding(.horizontal, 7)
                            .padding(.vertical, 3)
                            .foregroundStyle(.white)
                            .background(task.type == "exam" ? StudyStyle.red : StudyStyle.blue, in: Capsule())
                            .fixedSize()
                        Text(task.sourceLabel)
                            .font(.caption)
                            .foregroundStyle(StudyStyle.secondary)
                            .lineLimit(1)
                            .fixedSize(horizontal: true, vertical: false)
                    }
                    Text(task.title)
                        .font(.headline)
                        .foregroundStyle(StudyStyle.ink)
                        .lineLimit(2)
                        .multilineTextAlignment(.leading)
                    HStack(spacing: 5) {
                        if item.done {
                            Text(task.type == "exam" ? "已结束" : "已完成").foregroundStyle(StudyStyle.green)
                        } else if task.type == "exam" {
                            Text(item.ongoing ? "正在进行" : "待考").foregroundStyle(StudyStyle.orange)
                        }
                        Text(item.timeLabel(now: now)).foregroundStyle(StudyStyle.secondary)
                    }
                    .font(.caption)
                    .lineLimit(2)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            HStack(spacing: 14) {
                if let url = task.platformURL {
                    Link(task.openLabel, destination: url)
                }
                NavigationLink("详情") { TaskDetailView(model: model, original: task) }
                Spacer(minLength: 0)
                Button(ignored ? "恢复" : "忽略") { toggleIgnore() }
                    .buttonStyle(StudyButtonStyle())
                    .disabled(model.busy)
                if ignored {
                    Button("删除", role: .destructive) { deleting = true }
                        .disabled(model.busy)
                }
            }
            .lineLimit(1)
            .minimumScaleFactor(0.8)
            .font(.subheadline.weight(.medium))
        }
        .studyCard()
    }

    private func toggleIgnore() {
        model.edit(task, ignored ? "unignore" : "ignore")
    }
}

private extension View {
    @MainActor
    func confirmTaskDeletion(model: InboxModel, task: StudyTask, deleting: Binding<Bool>) -> some View {
        alert("永久删除任务？", isPresented: deleting) {
            Button("删除", role: .destructive) { model.edit(task, "delete") }
                .disabled(model.busy)
            Button("取消", role: .cancel) {}
        } message: {
            Text("「\(task.title)」将永久屏蔽。")
        }
    }
}

private struct TaskDetailView: View {
    @ObservedObject var model: InboxModel
    let original: StudyTask
    @State private var deleting = false
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        let task = model.state.tasks[original.id] ?? original
        let ignored = model.state.ignored[task.id] != nil
        StudyPage("任务详情") {
            VStack(alignment: .leading, spacing: 14) {
                Text(task.title).font(.headline)
                LabeledContent("平台", value: task.sourceLabel)
                LabeledContent("类型", value: task.typeLabel)
                LabeledContent("状态", value: ["todo": "待处理", "done": "已完成", "unknown": "未知"][task.status] ?? task.status)
                if let course = task.course { LabeledContent("课程", value: course) }
                if let start = task.start_at {
                    LabeledContent("开始", value: start.replacingOccurrences(of: "T", with: " "))
                }
                if let due = task.due_at ?? task.due_date_hint {
                    LabeledContent("截止", value: due.replacingOccurrences(of: "T", with: " "))
                }
                if let url = task.platformURL { Link("打开原平台", destination: url) }
            }
            .studyCard()
            if model.state.tasks[task.id] != nil {
                VStack(alignment: .leading, spacing: 16) {
                    Button(task.status == "done" ? "标为待处理" : "标为完成") {
                        model.edit(task, "status", status: task.status == "done" ? "todo" : "done")
                    }
                    Button(ignored ? "恢复任务" : "忽略任务") {
                        model.edit(task, ignored ? "unignore" : "ignore")
                        dismiss()
                    }
                    Button("删除任务", role: .destructive) { deleting = true }
                }
                .disabled(model.busy)
                .studyCard()
            }
        }
        .confirmTaskDeletion(model: model, task: task, deleting: $deleting)
        .onChange(of: model.state.tasks[task.id] == nil) { _, deleted in
            if deleted { dismiss() }
        }
    }
}
