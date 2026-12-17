import SwiftUI

struct GradesView: View {
    @ObservedObject var overview: OverviewModel
    @AppStorage("pcAddress") private var address = ""
    @AppStorage("pcToken") private var token = ""

    @State private var editing = false
    @State private var alertMessage: String?

    private var hasPCAddress: Bool {
        !address.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private var canWrite: Bool {
        hasPCAddress && !overview.isOfflineCache && !overview.writing
    }

    private var visibleGrades: [GradeRow] {
        let all = overview.overview?.grades ?? []
        return all.filter { editing || !($0.ignored ?? false) }
    }

    var body: some View {
        List {
            if overview.errorMessage != nil || overview.cachedAt != nil {
                Section {
                    OverviewStatusBanner(overview: overview)
                }
            }

            if overview.overview == nil {
                Section {
                    ContentUnavailableView {
                        Label("暂无成绩缓存", systemImage: "graduationcap")
                    } description: {
                        Text(hasPCAddress ? "下拉刷新从电脑端获取教务汇总、二课学分和单科成绩。" : "请先在「设置」填写电脑根地址后刷新。")
                    } actions: {
                        if hasPCAddress {
                            Button("立即刷新") {
                                Task { await overview.refresh(address: address, token: token) }
                            }
                            .buttonStyle(.borderedProminent)
                        }
                    }
                }
            } else {
                if let summary = overview.overview?.academic_summary?.summary {
                    academicSummarySection(summary)
                }
                innovationSection(overview.overview?.innovation_credits)
                gradesSection
            }
        }
        .navigationTitle("成绩")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItemGroup(placement: .topBarTrailing) {
                Button(editing ? "完成" : "编辑") {
                    editing.toggle()
                }
                .disabled(overview.overview == nil || overview.writing)

                Button {
                    Task { await overview.refresh(address: address, token: token) }
                } label: {
                    if overview.loading { ProgressView() } else { Image(systemName: "arrow.clockwise") }
                }
                .disabled(overview.loading)
            }
        }
        .refreshable {
            await overview.refresh(address: address, token: token)
        }
        .task {
            if hasPCAddress {
                await overview.refresh(address: address, token: token)
            }
        }
        .alert("操作失败", isPresented: Binding(get: { alertMessage != nil }, set: { if !$0 { alertMessage = nil } })) {
            Button("确定", role: .cancel) {}
        } message: {
            Text(alertMessage ?? "")
        }
    }

    private func academicSummarySection(_ summary: AcademicSummaryDetail) -> some View {
        let earnedText = nonEmpty(summary.earned_credits) ?? "—"
        let requiredText = nonEmpty(summary.required_credits) ?? "—"
        let earnedNum = summary.earned_credits.flatMap(Double.init)
        let requiredNum = summary.required_credits.flatMap(Double.init)

        return Section("教务官方学业汇总") {
            VStack(alignment: .leading, spacing: 12) {
                HStack(alignment: .firstTextBaseline) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(summary.scope.map { $0.isEmpty ? "平均学分绩点" : "平均学分绩点（\($0)）" } ?? "平均学分绩点")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                        Text(nonEmpty(summary.gpa) ?? "—")
                            .font(.system(size: 34, weight: .bold, design: .rounded))
                    }
                    Spacer()
                    VStack(alignment: .trailing, spacing: 2) {
                        Text("已获 / 要求学分")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                        Text("\(earnedText) / \(requiredText)")
                            .font(.title3.weight(.semibold))
                    }
                }

                if let earnedNum, let requiredNum, earnedNum >= 0, requiredNum > 0 {
                    ProgressView(value: min(earnedNum, requiredNum), total: requiredNum)
                        .tint(.accentColor)
                }

                if let fetched = nonEmpty(summary.fetched_at) {
                    Text("来自教务学业情况查询，获取于 \(fetched.replacingOccurrences(of: "T", with: " "))")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
            }
            .padding(.vertical, 4)
        }
    }

    private func innovationSection(_ payload: InnovationCreditsPayload?) -> some View {
        Section("创新创业 / 二课学分") {
            if let status = payload?.status, let notice = innovationStatusNotice(status, fetchedAt: payload?.fetched_at) {
                Text(notice)
                    .font(.footnote)
                    .foregroundStyle(.orange)
            }

            let items = payload?.items ?? []
            if items.isEmpty {
                Text("教务暂无创新创业/二课学分记录")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            } else {
                VStack(spacing: 8) {
                    HStack {
                        Text("项目类别").frame(maxWidth: .infinity, alignment: .leading)
                        Text("要求").frame(width: 52, alignment: .trailing)
                        Text("有效").frame(width: 52, alignment: .trailing)
                        Text("退回").frame(width: 52, alignment: .trailing)
                    }
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.secondary)

                    Divider()

                    ForEach(items) { item in
                        HStack {
                            Text(InnovationCreditItem.displayCell(item.category))
                                .frame(maxWidth: .infinity, alignment: .leading)
                            Text(InnovationCreditItem.displayCell(item.required))
                                .frame(width: 52, alignment: .trailing)
                            Text(InnovationCreditItem.displayCell(item.earned))
                                .frame(width: 52, alignment: .trailing)
                            Text(InnovationCreditItem.displayCell(item.returned))
                                .frame(width: 52, alignment: .trailing)
                        }
                        .font(.subheadline)
                    }
                }
                .padding(.vertical, 2)
            }

            if let fetched = nonEmpty(payload?.fetched_at) {
                Text("获取于 \(fetched.replacingOccurrences(of: "T", with: " ")) · 仅教务认定分值")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }
        }
    }

    private var gradesSection: some View {
        Section {
            if editing && !canWrite {
                Label("离线模式或未连接电脑时无法修改忽略状态", systemImage: "wifi.slash")
                    .font(.footnote)
                    .foregroundStyle(.orange)
            }
            if visibleGrades.isEmpty {
                Text("教务暂未公布课程成绩")
                    .foregroundStyle(.secondary)
            } else {
                ForEach(visibleGrades) { grade in
                    gradeCard(grade)
                }
            }
        } header: {
            Text("课程成绩（\(visibleGrades.count)）")
        } footer: {
            if editing {
                Text("忽略仅隐藏单科成绩卡片，不影响上方学业汇总与二课学分。")
            }
        }
    }

    private func gradeCard(_ grade: GradeRow) -> some View {
        let isIgnored = grade.ignored ?? false
        return HStack(alignment: .center, spacing: 12) {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    Text(grade.course)
                        .font(.headline)
                    if isIgnored {
                        Text("已忽略")
                            .font(.caption2)
                            .padding(.horizontal, 6)
                            .padding(.vertical, 2)
                            .background(Color.secondary.opacity(0.2))
                            .clipShape(Capsule())
                    }
                }
                Text(gradeMeta(grade))
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }

            Spacer()

            Text(formattedScore(grade.score))
                .font(.title3.weight(.bold).monospacedDigit())

            if editing {
                Button(isIgnored ? "恢复" : "忽略") {
                    Task {
                        if let err = await overview.toggleGradeIgnored(grade, address: address, token: token) {
                            alertMessage = err
                        }
                    }
                }
                .buttonStyle(.bordered)
                .tint(isIgnored ? .blue : .orange)
                .disabled(!canWrite)
            }
        }
        .opacity(isIgnored ? 0.52 : 1.0)
        .padding(.vertical, 2)
    }

    private func gradeMeta(_ grade: GradeRow) -> String {
        var parts: [String] = []
        if let maxVal = grade.max_score.flatMap(Double.init), maxVal > 0, let maxStr = grade.max_score {
            parts.append("满分 \(maxStr)")
        }
        if let gpa = nonEmpty(grade.gpa) { parts.append("绩点 \(gpa)") }
        if let gpaCredit = nonEmpty(grade.gpa_credit) { parts.append("学分绩点 \(gpaCredit)") }
        if let credit = nonEmpty(grade.credit) { parts.append("学分 \(credit)") }
        return parts.isEmpty ? "教务官方" : parts.joined(separator: " · ")
    }

    private func formattedScore(_ raw: String) -> String {
        if let num = Double(raw), num.isFinite {
            return String(format: "%.1f", num)
        }
        return raw.isEmpty ? "—" : raw
    }

    private func nonEmpty(_ value: String?) -> String? {
        guard let trimmed = value?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return nil
        }
        return trimmed
    }

    private func innovationStatusNotice(_ status: String, fetchedAt: String?) -> String? {
        let base: String?
        switch status {
        case "needs_reauth":
            base = "教务登录已失效，请重新登录后在电脑同步。"
        case "needs_vpn":
            base = "无法连接教务，请接入校园网或开启零信任后同步。"
        case "error":
            base = "暂时无法读取教务创新创业学分，请稍后重试。"
        default:
            base = nil
        }
        guard let base else { return nil }
        if nonEmpty(fetchedAt) != nil {
            return base + " 当前显示上次成功获取的数据。"
        }
        return base
    }
}
