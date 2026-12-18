import SwiftUI

struct OnlineCoursesView: View {
    @ObservedObject var overview: OverviewModel
    @AppStorage("pcAddress") private var address = ""
    @AppStorage("pcToken") private var token = ""

    @ObservedObject var model: InboxModel
    let courses: [OnlineCourse]
    let hasLocalCourses: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            OverviewStatusBanner(overview: overview)
            if courses.isEmpty && !hasLocalCourses {
                ContentUnavailableView {
                    Label("暂无网课", systemImage: "play.rectangle")
                } description: {
                    Text(address.isEmpty ? "连接电脑后可查看网课进度" : "下拉刷新网课进度")
                }
                .studyCard()
            }
            ForEach(courses) { course in
                courseCard(course)
                    .studyCard()
            }
        }
        .task {
            if !address.isEmpty { await overview.refresh(address: address, token: token) }
        }
    }

    private func courseCard(_ course: OnlineCourse) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .top) {
                Circle().fill(StudyStyle.courseColor(course.name))
                    .frame(width: 7, height: 7)
                    .padding(.top, 7)
                Text(course.name)
                    .font(.headline)
                    .foregroundStyle(StudyStyle.ink)
                    .lineLimit(2)
                Spacer()
                Text(Platform(rawValue: course.source)?.label ?? course.source)
                    .font(.caption2.weight(.medium))
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .background(StudyStyle.blue.opacity(0.14))
                    .foregroundStyle(StudyStyle.blue)
                    .clipShape(Capsule())
            }

            ProgressView(value: course.progressRatio)
                .tint(course.completed ? StudyStyle.green : StudyStyle.blue)
                .accessibilityLabel("\(course.name)学习进度")

            HStack {
                Text("已完成 \(course.items_done)/\(course.items_total)（\(course.progressPercent)%）")
                Spacer()
                let chCount = course.chapter_count ?? course.chapters?.count ?? 0
                if chCount > 0 {
                    Text("\(chCount) 章")
                }
            }
            .font(.caption)
            .foregroundStyle(StudyStyle.secondary)

            if let next = course.next {
                HStack(spacing: 6) {
                    Text(next.kind == "quiz" ? "测验" : "视频")
                        .font(.caption2.weight(.semibold))
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background((next.kind == "quiz" ? StudyStyle.orange : StudyStyle.blue).opacity(0.15))
                        .foregroundStyle(next.kind == "quiz" ? StudyStyle.orange : StudyStyle.blue)
                        .clipShape(Capsule())
                    Text(nextLabel(next))
                        .font(.footnote)
                        .lineLimit(2)
                }
            } else if course.completed {
                Label("全部视频与章节测验已完成", systemImage: "checkmark.circle.fill")
                    .font(.footnote)
                    .foregroundStyle(.green)
            } else {
                Text("暂无下一项学习内容，请到原平台查看")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }

            HStack {
                if let rawURL = course.open_url ?? course.next?.url, let url = URL(string: rawURL),
                   ["http", "https"].contains(url.scheme?.lowercased() ?? ""), url.host != nil {
                    Link("打开网课", destination: url)
                        .font(.subheadline.weight(.medium))
                }
                Spacer()
                Button("忽略") { model.ignoreCourse(course) }
                    .buttonStyle(StudyButtonStyle())
                    .disabled(model.busy)
            }

            if let chapters = course.chapters, !chapters.isEmpty {
                DisclosureGroup("查看章节（\(chapters.count)）") {
                    VStack(alignment: .leading, spacing: 8) {
                        ForEach(chapters) { chapter in
                            let doneCount = chapter.items.filter { $0.status == "done" }.count
                            VStack(alignment: .leading, spacing: 4) {
                                HStack {
                                    Text("第 \(chapter.no) 章 · \(chapter.title)")
                                        .font(.caption.weight(.semibold))
                                    Spacer()
                                    Text("\(doneCount)/\(chapter.items.count)")
                                        .font(.caption2)
                                        .foregroundStyle(StudyStyle.secondary)
                                }
                                ForEach(chapter.items) { item in
                                    HStack(spacing: 6) {
                                        Image(systemName: item.status == "done" ? "checkmark.circle.fill" : "circle")
                                            .font(.caption2)
                                            .foregroundStyle(item.status == "done" ? StudyStyle.green : StudyStyle.secondary)
                                        Text(item.kind == "quiz" ? "[测验]" : "[视频]")
                                            .font(.caption2)
                                            .foregroundStyle(StudyStyle.secondary)
                                        Text([item.section_no, item.title].compactMap { $0 }.joined(separator: " "))
                                            .font(.caption)
                                            .lineLimit(2)
                                    }
                                }
                            }
                            .padding(.top, 2)
                        }
                    }
                    .padding(.top, 4)
                }
                .font(.footnote)
            }
        }
    }

    private func nextLabel(_ next: OnlineNextItem) -> String {
        var prefixParts: [String] = []
        if let chNo = next.chapter_no { prefixParts.append("第\(chNo)章") }
        if let secNo = next.section_no, !secNo.isEmpty { prefixParts.append(secNo) }
        let prefix = prefixParts.joined(separator: " ")
        return prefix.isEmpty ? next.title : "\(prefix) \(next.title)"
    }
}
