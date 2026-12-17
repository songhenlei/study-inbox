import SwiftUI

struct MoreView: View {
    @ObservedObject var inbox: InboxModel
    @ObservedObject var overview: OverviewModel
    @ObservedObject var agent: AgentModel
    @AppStorage("pcAddress") private var address = ""
    @AppStorage("pcToken") private var token = ""

    @State private var showingPCWeb = false

    private var hasPCAddress: Bool {
        !address.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    var body: some View {
        List {
            Section("学习总览（电脑同步缓存）") {
                NavigationLink {
                    ScheduleView(overview: overview)
                } label: {
                    Label {
                        HStack {
                            Text("日程表")
                            Spacer()
                            if let data = overview.overview {
                                Text("\(data.timetable.count) 课 · \(data.schedule.count) 日程")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        }
                    } icon: {
                        Image(systemName: "calendar")
                    }
                }

                NavigationLink {
                    GradesView(overview: overview)
                } label: {
                    Label {
                        HStack {
                            Text("成绩与二课")
                            Spacer()
                            if let gpa = overview.overview?.academic_summary?.summary?.gpa, !gpa.isEmpty {
                                Text("GPA \(gpa)")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        }
                    } icon: {
                        Image(systemName: "graduationcap")
                    }
                }

                NavigationLink {
                    OnlineCoursesView(overview: overview)
                } label: {
                    Label {
                        HStack {
                            Text("网课进度")
                            Spacer()
                            if let count = overview.overview?.online_courses?.courses.count {
                                Text("\(count) 门")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        }
                    } icon: {
                        Image(systemName: "play.rectangle")
                    }
                }
            }

            Section("智能助手") {
                NavigationLink {
                    AgentView(agent: agent, inbox: inbox, overview: overview)
                } label: {
                    Label {
                        HStack {
                            Text("内置 Agent")
                            Spacer()
                            Text(agent.config.isConfigured ? agent.config.model : "未配置")
                                .font(.caption)
                                .foregroundStyle(agent.config.isConfigured ? Color.secondary : Color.orange)
                                .lineLimit(1)
                        }
                    } icon: {
                        Image(systemName: "sparkles")
                    }
                }
            }

            Section("电脑端") {
                Button {
                    showingPCWeb = true
                } label: {
                    Label {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("电脑端完整视图")
                                .foregroundStyle(.primary)
                            Text("打开电脑 Web 端全功能（Agent、课表编辑、导出等）")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                    } icon: {
                        Image(systemName: "desktopcomputer")
                    }
                }
            }

            Section("电脑总览缓存") {
                if overview.errorMessage != nil || overview.cachedAt != nil {
                    OverviewStatusBanner(overview: overview)
                } else {
                    Text(hasPCAddress ? "尚未获取电脑总览快照" : "请先在「设置」中填写电脑根地址")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
                Button {
                    Task { await overview.refresh(address: address, token: token) }
                } label: {
                    HStack {
                        Text("立即刷新电脑总览")
                        if overview.loading { ProgressView() }
                    }
                }
                .disabled(overview.loading || !hasPCAddress)
            }
        }
        .refreshable {
            await overview.refresh(address: address, token: token)
        }
        .fullScreenCover(isPresented: $showingPCWeb) {
            PCWebView()
        }
    }
}
