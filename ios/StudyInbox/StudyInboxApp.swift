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
                .task { await model.start(overview: overview) }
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

    var body: some View {
        TabView {
            NavigationStack { LearningView(model: model, overview: overview) }
                .tabItem { Label("学习", systemImage: "book") }
            NavigationStack { ScheduleView(overview: overview) }
                .tabItem { Label("日程表", systemImage: "calendar") }
            NavigationStack { GradesView(overview: overview) }
                .tabItem { Label("课程成绩", systemImage: "graduationcap") }
            NavigationStack { AgentView(agent: agent, inbox: model, overview: overview) }
                .tabItem { Label("Agent", systemImage: "sparkles") }
            NavigationStack { SettingsView(model: model, overview: overview, agent: agent) }
                .tabItem { Label("设置", systemImage: "gearshape") }
        }
        .tint(StudyStyle.blue)
        .preferredColorScheme(.light)
    }
}
