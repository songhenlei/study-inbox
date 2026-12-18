import SwiftUI
import UIKit
import UniformTypeIdentifiers

struct ScheduleView: View {
    @ObservedObject var overview: OverviewModel
    @AppStorage("pcAddress") private var address = ""
    @AppStorage("pcToken") private var token = ""

    private enum ActiveSheet: Identifiable {
        case createSchedule
        case editSchedule(ScheduleEvent)
        case course(TimetableRow)
        case exam(OverviewExam)
        case share(URL)

        var id: String {
            switch self {
            case .createSchedule: return "create"
            case let .editSchedule(ev): return "edit-\(ev.id)"
            case let .course(row): return "course-\(row.id)"
            case let .exam(ex): return "exam-\(ex.id)"
            case let .share(url): return "share-\(url.absoluteString)"
            }
        }
    }

    @State private var selectedWeek: Int = 1
    @State private var initializedWeek = false
    @State private var activeSheet: ActiveSheet?
    @State private var choosingPDF = false
    @State private var confirmingImport = false
    @State private var importing = false
    @State private var importFocusDay: Int?
    @State private var exporting = false
    @State private var alertMessage: String?

    private let dayNames = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    private let endHour = 24
    private let hourHeight: CGFloat = 56
    private let columnWidth: CGFloat = 128

    private var hasPCAddress: Bool {
        !address.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private var term: ResolvedTerm {
        overview.resolvedTerm
    }

    private var currentWeekNumber: Int {
        TermScheduleLogic.currentWeek(for: Date(), term: term)
    }

    private var weekTitle: String {
        selectedWeek < 1 ? "开学前 \(1 - selectedWeek) 周" : "第 \(selectedWeek) 周"
    }

    private var weekDates: [Date] {
        TermScheduleLogic.weekDates(week: selectedWeek, term: term)
    }

    private var blocks: [ScheduleBlock] {
        guard let data = overview.overview else { return [] }
        return TermScheduleLogic.blocks(
            forWeek: selectedWeek,
            term: term,
            timetable: data.timetable,
            schedule: data.schedule,
            exams: data.exams
        )
    }

    var body: some View {
        VStack(spacing: 10) {
            weekHeader.studyCard(padding: 8)
            OverviewStatusBanner(overview: overview)
            ScrollView {
                contentBody
                    .studyCard(padding: 8)
                    .padding(.bottom, 12)
            }
            .refreshable { await overview.refresh(address: address, token: token) }
        }
        .padding(.horizontal, 12)
        .background(StudyStyle.page)
        .navigationTitle("日程表")
        .navigationBarTitleDisplayMode(.large)
        .toolbarBackground(StudyStyle.page, for: .navigationBar)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                HStack(spacing: 8) {
                    Button(importing ? "导入中…" : "导入日程表") {
                        guard hasPCAddress else {
                            alertMessage = PCClientError.missingAddress.errorDescription
                            return
                        }
                        confirmingImport = true
                    }
                    .buttonStyle(StudyButtonStyle(primary: true))
                    .disabled(importing || overview.writing)

                    Button("新建日程") {
                        guard hasPCAddress else {
                            alertMessage = PCClientError.missingAddress.errorDescription
                            return
                        }
                        activeSheet = .createSchedule
                    }
                    .buttonStyle(StudyButtonStyle())
                    .disabled(overview.writing)

                    Menu {
                        Button("导出日程", systemImage: "square.and.arrow.up") {
                            Task { await exportICS() }
                        }
                        .disabled(!hasPCAddress || exporting || importing)
                        Button("刷新", systemImage: "arrow.clockwise") {
                            Task { await overview.refresh(address: address, token: token) }
                        }
                        .disabled(overview.loading || importing)
                    } label: {
                        if exporting || overview.loading {
                            ProgressView()
                        } else {
                            Image(systemName: "ellipsis.circle")
                        }
                    }
                    .accessibilityLabel("日程操作")
                }
            }
        }
        .confirmationDialog("导入日程表", isPresented: $confirmingImport, titleVisibility: .visible) {
            Button("选择 PDF") { choosingPDF = true }
            Button("取消", role: .cancel) {}
        } message: {
            Text("将替换上次导入的课程，保留自建日程。请选择教务 PDF，整个上传请求不能超过 10 MB。")
        }
        .fileImporter(isPresented: $choosingPDF, allowedContentTypes: [.pdf]) { (result: Result<URL, Error>) in
            switch result {
            case let .success(url):
                Task { await importPDF(url) }
            case let .failure(error):
                if (error as? CocoaError)?.code != .userCancelled && (error as? URLError)?.code != .cancelled {
                    alertMessage = PCClientError.unreadablePDF.errorDescription
                }
            }
        }
        .task {
            if !initializedWeek {
                selectedWeek = currentWeekNumber
                initializedWeek = true
            }
            if hasPCAddress {
                await overview.refresh(address: address, token: token)
            }
        }
        .onChange(of: term.startMonday) { _, _ in
            if !importing && importFocusDay == nil { selectedWeek = currentWeekNumber }
        }
        .sheet(item: $activeSheet) { sheet in
            switch sheet {
            case .createSchedule:
                ScheduleEditorSheet(
                    event: nil,
                    defaultDate: selectedWeek == currentWeekNumber ? Date() : (weekDates.first ?? Date()),
                    isOffline: overview.isOffline || !hasPCAddress,
                    onSave: { input in
                        await overview.createSchedule(input, address: address, token: token)
                    },
                    onDelete: nil
                )
            case let .editSchedule(existing):
                ScheduleEditorSheet(
                    event: existing,
                    defaultDate: weekDates.first ?? Date(),
                    isOffline: overview.isOffline || !hasPCAddress,
                    onSave: { input in
                        await overview.updateSchedule(id: existing.id, input, address: address, token: token)
                    },
                    onDelete: {
                        await overview.deleteSchedule(id: existing.id, address: address, token: token)
                    }
                )
            case let .course(course):
                CourseDetailSheet(course: course, term: term)
            case let .exam(exam):
                ExamDetailSheet(exam: exam)
            case let .share(url):
                ActivityShareSheet(items: [url])
            }
        }
        .alert("提示", isPresented: Binding(get: { alertMessage != nil }, set: { if !$0 { alertMessage = nil } })) {
            Button("确定", role: .cancel) {}
        } message: {
            Text(alertMessage ?? "")
        }
    }

    private var weekHeader: some View {
        HStack(spacing: 10) {
            Button {
                selectedWeek -= 1
            } label: {
                Image(systemName: "chevron.left")
                    .padding(6)
            }
            .accessibilityLabel("上一周")
            .disabled(selectedWeek <= min(1, currentWeekNumber))

            VStack(spacing: 2) {
                Text(weekTitle)
                    .font(.headline)
                if let first = weekDates.first, let last = weekDates.last {
                    Text("\(shortDate(first)) – \(shortDate(last))")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
            .frame(maxWidth: .infinity)

            if selectedWeek != currentWeekNumber {
                Button("回到本周") {
                    selectedWeek = currentWeekNumber
                }
                .font(.caption.weight(.medium))
                .buttonStyle(StudyButtonStyle())
            }

            Button {
                selectedWeek += 1
            } label: {
                Image(systemName: "chevron.right")
                    .padding(6)
            }
            .accessibilityLabel("下一周")
            .disabled(selectedWeek >= max(53, currentWeekNumber))
        }
    }

    @ViewBuilder
    private var contentBody: some View {
        let weekBlocks = blocks
        if importing {
            ProgressView("正在导入日程表…")
                .frame(maxWidth: .infinity, minHeight: 180)
        } else if overview.overview == nil {
            ContentUnavailableView {
                Label("暂无日程数据", systemImage: "calendar")
            } description: {
                Text(hasPCAddress ? "下拉刷新或导入教务 PDF。" : "请先在设置 → 连接电脑填写电脑地址")
            }
        } else if weekBlocks.isEmpty {
            ContentUnavailableView {
                Label("\(weekTitle)暂无安排", systemImage: "calendar.badge.clock")
            } description: {
                Text("可以切换周次、导入日程表或新建日程。")
            }
        } else {
            weekGrid(weekBlocks)
        }
    }

    private func weekGrid(_ weekBlocks: [ScheduleBlock]) -> some View {
        let dates = weekDates
        let startHour = min(6, (weekBlocks.map(\.startMinutes).min() ?? 360) / 60)
        let totalHours = endHour - startHour
        let totalHeight = CGFloat(totalHours) * hourHeight + 44
        let todayKey = TermScheduleLogic.dateOnlyFormatter().string(from: Date())

        return ScrollViewReader { proxy in
            HStack(alignment: .top, spacing: 0) {
                // Left time axis
                VStack(spacing: 0) {
                    Color.clear.frame(width: 46, height: 44)
                    ZStack(alignment: .topLeading) {
                        Color.clear.frame(width: 46, height: totalHeight)
                        ForEach(startHour..<endHour, id: \.self) { hour in
                            Text(String(format: "%02d:00", hour))
                                .font(.caption2)
                                .foregroundStyle(.secondary)
                                .frame(width: 44, alignment: .trailing)
                                .offset(y: CGFloat(hour - startHour) * hourHeight - 6)
                        }
                    }
                }

                // Horizontally scrollable 7 day columns
                ScrollView(.horizontal, showsIndicators: true) {
                    HStack(alignment: .top, spacing: 4) {
                        ForEach(0..<7, id: \.self) { index in
                            let dayNum = index + 1
                            let date = index < dates.count ? dates[index] : Date()
                            let isToday = TermScheduleLogic.dateOnlyFormatter().string(from: date) == todayKey
                            let dayBlocks = weekBlocks.filter { $0.dayIndex == dayNum }
                            let columns = TermScheduleLogic.dayColumns(dayBlocks, minimumMinutes: minimumBlockMinutes)
                            let width = columnWidth * CGFloat(max(1, columns.count))

                            VStack(spacing: 0) {
                                // Day header
                                VStack(spacing: 2) {
                                    Text(dayNames[index])
                                        .font(.caption.weight(isToday ? .bold : .medium))
                                        .foregroundStyle(isToday ? Color.accentColor : .primary)
                                    Text(shortDate(date))
                                        .font(.caption2)
                                        .foregroundStyle(isToday ? Color.accentColor : .secondary)
                                }
                                .frame(width: width, height: 44)
                                .background(isToday ? Color.accentColor.opacity(0.1) : Color(uiColor: .secondarySystemGroupedBackground))
                                .clipShape(RoundedRectangle(cornerRadius: 6))

                                // Day timeline canvas
                                ZStack(alignment: .topLeading) {
                                    // Hour divider lines
                                    ForEach(0..<totalHours, id: \.self) { idx in
                                        Rectangle()
                                            .fill(StudyStyle.separator)
                                            .frame(width: width, height: 0.5)
                                            .offset(y: CGFloat(idx) * hourHeight)
                                    }

                                    ForEach(columns.indices, id: \.self) { column in
                                        ForEach(columns[column]) { block in
                                            blockView(block)
                                                .offset(x: columnWidth * CGFloat(column),
                                                        y: CGFloat(block.startMinutes - startHour * 60) / 60 * hourHeight)
                                        }
                                    }
                                }
                                .frame(width: width, height: totalHeight, alignment: .topLeading)
                                .clipped()
                            }
                            .id("weekday-\(dayNum)")
                        }
                    }
                    .padding(.trailing, 8)
                }
                .onAppear {
                    if let day = importFocusDay {
                        proxy.scrollTo("weekday-\(day)", anchor: .leading)
                        importFocusDay = nil
                    }
                }
            }
            .padding(.bottom, 16)
        }
    }

    private var minimumBlockMinutes: Int { Int((CGFloat(44 * 60) / hourHeight).rounded(.up)) }

    private func blockHeight(_ block: ScheduleBlock) -> CGFloat {
        let raw = CGFloat(block.endMinutes - block.startMinutes) / 60.0 * hourHeight
        return max(44, raw - 2)
    }

    private func blockColor(_ kind: ScheduleBlockKind) -> Color {
        switch kind {
        case .course: return StudyStyle.blue
        case .schedule: return .teal
        case .exam: return StudyStyle.red
        }
    }

    private func blockView(_ block: ScheduleBlock) -> some View {
        let tint = blockColor(block.kind)
        return Button {
            switch block.kind {
            case .course:
                if let row = block.courseRow { activeSheet = .course(row) }
            case .schedule:
                if let ev = block.scheduleEvent { activeSheet = .editSchedule(ev) }
            case .exam:
                if let ex = block.exam { activeSheet = .exam(ex) }
            }
        } label: {
            VStack(alignment: .leading, spacing: 2) {
                Text(block.title)
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(StudyStyle.ink)
                    .lineLimit(2)
                    .truncationMode(.tail)

                Text(block.timeLabel)
                    .font(.caption2.monospacedDigit())
                    .lineLimit(1)
                    .minimumScaleFactor(0.8)

                if let subtitle = block.subtitle, !subtitle.isEmpty {
                    Text(subtitle)
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                        .truncationMode(.tail)
                }

                if let note = block.note, !note.isEmpty {
                    Text(note)
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                        .lineLimit(2)
                        .truncationMode(.tail)
                        .padding(.top, 1)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .padding(.horizontal, 6)
            .padding(.vertical, 4)
            .frame(width: columnWidth - 4, height: blockHeight(block), alignment: .topLeading)
            .background(tint.opacity(0.14))
            .overlay(
                RoundedRectangle(cornerRadius: 6)
                    .strokeBorder(tint.opacity(0.45), lineWidth: 1)
            )
            .clipShape(RoundedRectangle(cornerRadius: 6))
        }
        .buttonStyle(.plain)
        .accessibilityLabel([block.title, block.timeLabel, block.subtitle, block.note].compactMap { $0 }.joined(separator: "，"))
        .padding(.horizontal, 2)
    }

    private func shortDate(_ date: Date) -> String {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.timeZone = TermScheduleLogic.beijingTimeZone
        f.dateFormat = "M/d"
        return f.string(from: date)
    }

    @MainActor
    private func importPDF(_ url: URL) async {
        guard !importing else { return }
        importing = true
        defer { importing = false }
        do {
            let count = try await overview.importTimetablePDF(from: url, address: address, token: token)
            let success = "已导入 \(count) 条课程"
            if let error = overview.errorMessage {
                alertMessage = "\(success)。刷新失败，请下拉刷新。\n\(error)"
                return
            }
            let rows = overview.overview?.timetable ?? []
            let imported = rows.filter { $0.source == "import" }
            if count > 0 {
                let visible = (imported.isEmpty ? rows : imported).filter {
                    (1...7).contains($0.day) && TermScheduleLogic.periodTimeRange(start: $0.start, end: $0.end, term: term) != nil
                }
                selectedWeek = TermScheduleLogic.weekAfterImport(
                    visible, selected: selectedWeek, current: currentWeekNumber
                )
                importFocusDay = blocks.first(where: {
                    $0.kind == .course && (imported.isEmpty || $0.courseRow?.source == "import")
                })?.dayIndex
                if importFocusDay == nil {
                    alertMessage = "\(success)。当前无法显示课程，请在电脑检查学期周次和节次时间。"
                    return
                }
            }
            alertMessage = success
        } catch is CancellationError {
            return
        } catch {
            alertMessage = error.localizedDescription
        }
    }

    private func exportICS() async {
        exporting = true
        defer { exporting = false }
        do {
            let fileURL = try await overview.exportICSFile(address: address, token: token)
            activeSheet = .share(fileURL)
        } catch {
            alertMessage = "导出日程失败：\(error.localizedDescription)"
        }
    }
}

struct ScheduleEditorSheet: View {
    let event: ScheduleEvent?
    let defaultDate: Date
    let isOffline: Bool
    let onSave: (ScheduleWriteInput) async -> String?
    let onDelete: (() async -> String?)?

    @Environment(\.dismiss) private var dismiss
    @State private var title: String
    @State private var startDate: Date
    @State private var endDate: Date
    @State private var location: String
    @State private var note: String
    @State private var saving = false
    @State private var confirmDelete = false
    @State private var errorText: String?

    init(
        event: ScheduleEvent?,
        defaultDate: Date,
        defaultHour: Int = 9,
        isOffline: Bool,
        onSave: @escaping (ScheduleWriteInput) async -> String?,
        onDelete: (() async -> String?)?
    ) {
        self.event = event
        self.defaultDate = defaultDate
        self.isOffline = isOffline
        self.onSave = onSave
        self.onDelete = onDelete

        let defaultStart = TermScheduleLogic.calendar.date(bySettingHour: defaultHour, minute: 0, second: 0, of: defaultDate) ?? Date()
        let parsedStart = event.flatMap { TaskRules.due($0.start_at) }.flatMap { TaskRules.formatter().date(from: $0) }
        let parsedEnd = event.flatMap { TaskRules.due($0.end_at) }.flatMap { TaskRules.formatter().date(from: $0) }

        _title = State(initialValue: event?.title ?? "")
        _startDate = State(initialValue: parsedStart ?? defaultStart)
        _endDate = State(initialValue: parsedEnd ?? (parsedStart ?? defaultStart).addingTimeInterval(3600))
        _location = State(initialValue: event?.location ?? "")
        _note = State(initialValue: event?.note ?? "")
    }

    var body: some View {
        NavigationStack {
            Form {
                if isOffline {
                    Section {
                        Label("当前离线或未配置电脑地址，无法保存日程修改。", systemImage: "wifi.slash")
                            .font(.footnote)
                            .foregroundStyle(.orange)
                    }
                }
                Section("日程信息（北京时间）") {
                    TextField("标题（必填）", text: $title)
                    DatePicker("开始时间", selection: $startDate)
                    DatePicker("结束时间", selection: $endDate)
                    TextField("地点（可选）", text: $location)
                    TextField("备注（可选）", text: $note, axis: .vertical)
                        .lineLimit(2...5)
                }
                .disabled(saving)

                if let errorText {
                    Section {
                        Text(errorText)
                            .font(.footnote)
                            .foregroundStyle(.red)
                    }
                }

                if let onDelete {
                    Section {
                        Button("删除日程", role: .destructive) {
                            confirmDelete = true
                        }
                        .disabled(saving || isOffline)
                        .confirmationDialog("确认删除此日程？", isPresented: $confirmDelete) {
                            Button("删除", role: .destructive) {
                                Task {
                                    saving = true
                                    let err = await onDelete()
                                    saving = false
                                    if let err { errorText = err } else { dismiss() }
                                }
                            }
                        }
                    }
                }
            }
            .environment(\.timeZone, TermScheduleLogic.beijingTimeZone)
            .navigationTitle(event == nil ? "新建日程" : "编辑日程")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }
                        .disabled(saving)
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("保存") {
                        Task { await save() }
                    }
                    .disabled(saving || isOffline)
                }
            }
        }
        .interactiveDismissDisabled(saving)
    }

    private func save() async {
        guard !saving else { return }
        let trimmedTitle = title.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedTitle.isEmpty else {
            errorText = "请填写日程标题"
            return
        }
        guard endDate > startDate else {
            errorText = "结束时间必须晚于开始时间"
            return
        }
        saving = true
        let input = ScheduleWriteInput(
            title: trimmedTitle,
            start_at: TaskRules.clock(startDate),
            end_at: TaskRules.clock(endDate),
            location: location,
            note: note
        )
        let err = await onSave(input)
        saving = false
        if let err {
            errorText = err
        } else {
            dismiss()
        }
    }
}

private struct CourseDetailSheet: View {
    let course: TimetableRow
    let term: ResolvedTerm
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            List {
                Section("课程信息") {
                    Text(course.name).font(.headline)
                    if let range = TermScheduleLogic.periodTimeRange(start: course.start, end: course.end, term: term) {
                        LabeledContent("时间", value: range.text)
                    }
                    LabeledContent("周次", value: course.weeks)
                    if let room = course.room, !room.isEmpty { LabeledContent("地点", value: room) }
                    if let teacher = course.teacher, !teacher.isEmpty { LabeledContent("教师", value: teacher) }
                    if let credit = course.credit, !credit.isEmpty { LabeledContent("学分", value: credit) }
                    if let kch = course.kch, !kch.isEmpty { LabeledContent("课程代码", value: kch) }
                }
                if let note = course.note, !note.isEmpty {
                    Section("备注") {
                        Text(note)
                    }
                }
            }
            .navigationTitle("课程详情")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("关闭") { dismiss() }
                }
            }
        }
    }
}

private struct ExamDetailSheet: View {
    let exam: OverviewExam
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            List {
                Section("考试信息") {
                    Text(exam.title).font(.headline)
                    if let course = exam.course, !course.isEmpty { LabeledContent("课程", value: course) }
                    if let start = exam.start_at { LabeledContent("开始", value: start.replacingOccurrences(of: "T", with: " ")) }
                    if let due = TaskRules.due(exam.due_at), due > (TaskRules.due(exam.start_at) ?? "") {
                        LabeledContent("结束/截止", value: due.replacingOccurrences(of: "T", with: " "))
                    }
                    if let status = exam.status {
                        LabeledContent("状态", value: ["todo": "待处理", "done": "已完成", "unknown": "未知"][status] ?? status)
                    }
                    if let raw = exam.url, let url = URL(string: raw), ["http", "https"].contains(url.scheme?.lowercased() ?? "") {
                        Link("打开原平台", destination: url)
                    }
                }
            }
            .navigationTitle("考试详情")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("关闭") { dismiss() }
                }
            }
        }
    }
}
