import SwiftUI
import UIKit

struct OverviewStatusBanner: View {
    @ObservedObject var overview: OverviewModel

    var body: some View {
        if let error = overview.errorMessage {
            let prefix = overview.isOfflineCache ? "离线 · 显示上次数据。 " : ""
            Label(prefix + error, systemImage: "exclamationmark.triangle")
                .font(.footnote)
                .foregroundStyle(StudyStyle.ink)
                .fixedSize(horizontal: false, vertical: true)
        } else if overview.isOfflineCache {
            Label("离线 · 显示上次数据", systemImage: "wifi.slash")
                .font(.footnote)
                .foregroundStyle(StudyStyle.secondary)
        }
    }
}

struct ActivityShareSheet: UIViewControllerRepresentable {
    let items: [Any]

    func makeUIViewController(context: Context) -> UIActivityViewController {
        UIActivityViewController(activityItems: items, applicationActivities: nil)
    }

    func updateUIViewController(_ uiViewController: UIActivityViewController, context: Context) {}
}
