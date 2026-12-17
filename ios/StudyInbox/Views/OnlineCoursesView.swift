import SwiftUI

struct OnlineCoursesView: View {
    @ObservedObject var overview: OverviewModel
    @AppStorage("pcAddress") private var address = ""
    @AppStorage("pcToken") private var token = ""

    private var hasPCAddress: Bool {
        !address.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private var courses: [OnlineCourse] {
        overview.overview?.online_courses?.courses ?? []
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
                        Label("暂无网课缓存", systemImage: "play.rectangle")
                    } description: {
                        Text(hasPCAddress ? "下拉刷新从电脑端获取网课进度。" : "请先在「设置」填写电脑根地址后刷新。")
                    } actions: {
                        if hasPCAddress {
                            Button("立即刷新") {
                                Task { await overview.refresh(address: address, token: token) }
                            }
                            .buttonStyle(.borderedProminent)
                        }
                    }
                }
            } else if courses.isEmpty {
                Section {
                    ContentUnavailableView {
                        Label("暂无含视频或测验的网课", systemImage: "play.rectangle.on.rectangle")
                    } description: {
                        Text("电脑端暂未同步到网课进度。")
                    }
                }
            } else {
                Section("网课列表（只读 · 共 \(courses.count) 门）") {
                    ForEach(courses) { course in
                        courseCard(course)
                    }
                }
            }
        }
        .navigationTitle("网课")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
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
    }

    private func courseCard(_ course: OnlineCourse) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .top) {
                Text(course.name)
                    .font(.headline)
                Spacer()
                Text(Platform(rawValue: course.source)?.label ?? course.source)
                    .font(.caption2.weight(.medium))
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .background(Color.accentColor.opacity(0.14))
                    .foregroundStyle(Color.accentColor)
                    .clipShape(Capsule())
            }

            ProgressView(value: course.progressRatio)
                .tint(course.next == nil ? .green : .accentColor)

            HStack {
                Text("已完成 \(course.items_done)/\(course.items_total)（\(course.progressPercent)%）")
                Spacer()
                let chCount = course.chapter_count ?? course.chapters?.count ?? 0
                if chCount > 0 {
                    Text("\(chCount) 章")
                }
            }
            .font(.caption)
            .foregroundStyle(.secondary)

            if let next = course.next {
                HStack(spacing: 6) {
                    Text(next.kind == "quiz" ? "测验" : "视频")
                        .font(.caption2.weight(.semibold))
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background((next.kind == "quiz" ? Color.orange : Color.blue).opacity(0.15))
                        .foregroundStyle(next.kind == "quiz" ? .orange : .blue)
                        .clipShape(Capsule())
                    Text(nextLabel(next))
                        .font(.footnote)
                        .lineLimit(2)
                }
            } else {
                Label("全部视频与章节测验已完成", systemImage: "checkmark.circle.fill")
                    .font(.footnote)
                    .foregroundStyle(.green)
            }

            if let rawURL = course.open_url, let url = URL(string: rawURL),
               ["http", "https"].contains(url.scheme?.lowercased() ?? "") {
                Link("在浏览器打开课程", destination: url)
                    .font(.footnote)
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
                                        .foregroundStyle(.secondary)
                                }
                                ForEach(chapter.items) { item in
                                    HStack(spacing: 6) {
                                        Image(systemName: item.status == "done" ? "checkmark.circle.fill" : "circle")
                                            .font(.caption2)
                                            .foregroundStyle(item.status == "done" ? .green : .secondary)
                                        Text(item.kind == "quiz" ? "[测验]" : "[视频]")
                                            .font(.caption2)
                                            .foregroundStyle(.secondary)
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
        .padding(.vertical, 4)
    }

    private func nextLabel(_ next: OnlineNextItem) -> String {
        var prefixParts: [String] = []
        if let chNo = next.chapter_no { prefixParts.append("第\(chNo)章") }
        if let secNo = next.section_no, !secNo.isEmpty { prefixParts.append(secNo) }
        let prefix = prefixParts.joined(separator: " ")
        return prefix.isEmpty ? next.title : "\(prefix) \(next.title)"
    }
}
