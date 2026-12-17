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
        StudyPage("课程成绩") {
            OverviewStatusBanner(overview: overview)
            if overview.overview == nil {
                ContentUnavailableView {
                    Label("暂无课程成绩", systemImage: "graduationcap")
                } description: {
                    Text(hasPCAddress ? "下拉刷新课程成绩" : "连接电脑后可查看课程成绩")
                }
                .studyCard()
            } else {
                if let summary = overview.overview?.academic_summary?.summary {
                    academicSummarySection(summary)
                }
                innovationSection(overview.overview?.innovation_credits)
                gradesSection
            }
        }
        .toolbar {
            ToolbarItemGroup(placement: .topBarTrailing) {
                Button(editing ? "完成" : "编辑") { editing.toggle() }
                    .disabled(overview.overview == nil || overview.writing)
                Button("刷新") {
                    Task { await overview.refresh(address: address, token: token) }
                }
                .buttonStyle(StudyButtonStyle(primary: true))
                .disabled(overview.loading || overview.writing)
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

        return StudySection("教务官方") {
            VStack(alignment: .leading, spacing: 12) {
                HStack(alignment: .firstTextBaseline) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(summary.scope.map { $0.isEmpty ? "GPA" : "GPA（\($0)）" } ?? "GPA")
                            .font(.caption)
                            .foregroundStyle(StudyStyle.secondary)
                        Text(nonEmpty(summary.gpa) ?? "—")
                            .font(.system(size: 34, weight: .bold, design: .rounded))
                    }
                    Spacer()
                    VStack(alignment: .trailing, spacing: 2) {
                        Text("已获 / 要求学分")
                            .font(.caption)
                            .foregroundStyle(StudyStyle.secondary)
                        Text("\(earnedText) / \(requiredText)")
                            .font(.title3.weight(.semibold))
                    }
                }

                if let earnedNum, let requiredNum, earnedNum >= 0, requiredNum > 0 {
                    ProgressView(value: min(earnedNum, requiredNum), total: requiredNum)
                        .tint(StudyStyle.blue)
                }
            }
            .padding(.vertical, 4)
        }
    }

    private func innovationSection(_ payload: InnovationCreditsPayload?) -> some View {
        StudySection("创新创业 · 二课学分") {
            if !overview.isOfflineCache, let status = payload?.status, let notice = innovationStatusNotice(status) {
                Text(notice)
                    .font(.footnote)
                    .foregroundStyle(.orange)
            }

            let items = payload?.items ?? []
            if items.isEmpty {
                Text("暂无二课学分记录")
                    .font(.subheadline)
                    .foregroundStyle(StudyStyle.secondary)
            } else {
                VStack(spacing: 8) {
                    HStack {
                        Text("项目类别").frame(maxWidth: .infinity, alignment: .leading)
                        Text("要求").frame(width: 52, alignment: .trailing)
                        Text("有效").frame(width: 52, alignment: .trailing)
                        Text("退回").frame(width: 52, alignment: .trailing)
                    }
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(StudyStyle.secondary)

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
        }
    }

    @ViewBuilder
    private var gradesSection: some View {
        let grades = visibleGrades
        HStack(spacing: 6) {
            Text("单科成绩")
            Text(String(grades.count))
                .padding(.horizontal, 7)
                .padding(.vertical, 2)
                .background(StudyStyle.separator, in: Capsule())
        }
        .font(.footnote.weight(.semibold))
        .foregroundStyle(StudyStyle.secondary)
        .padding(.leading, 6)
        if grades.isEmpty {
            Text("暂无单科成绩")
                .foregroundStyle(StudyStyle.secondary)
                .studyCard()
        }
        ForEach(grades) { grade in
            gradeCard(grade).studyCard()
        }
    }

    private func gradeCard(_ grade: GradeRow) -> some View {
        let isIgnored = grade.ignored ?? false
        return HStack(alignment: .center, spacing: 12) {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    Text(grade.course)
                        .font(.headline)
                        .foregroundStyle(StudyStyle.ink)
                        .lineLimit(2)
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
                    .lineLimit(2)
                    .foregroundStyle(StudyStyle.secondary)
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
                .buttonStyle(StudyButtonStyle())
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

    private func innovationStatusNotice(_ status: String) -> String? {
        switch status {
        case "needs_reauth": return "教务登录已失效，请重新登录"
        case "needs_vpn": return "请接入校园网或开启零信任"
        case "error": return "二课学分暂时无法更新"
        default: return nil
        }
    }
}
