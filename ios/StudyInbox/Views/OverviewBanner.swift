import SwiftUI
import UIKit

struct OverviewStatusBanner: View {
    @ObservedObject var overview: OverviewModel

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            if let error = overview.errorMessage, !error.isEmpty {
                Label(error, systemImage: "exclamationmark.triangle.fill")
                    .font(.footnote)
                    .foregroundStyle(.orange)
            }
            if let cachedAt = overview.cachedAt {
                HStack(spacing: 6) {
                    if overview.isOfflineCache {
                        Text("离线缓存")
                            .font(.caption2.weight(.semibold))
                            .padding(.horizontal, 6)
                            .padding(.vertical, 2)
                            .background(Color.orange.opacity(0.18))
                            .foregroundStyle(.orange)
                            .clipShape(Capsule())
                    }
                    Text("数据获取于 \(cachedAt.replacingOccurrences(of: "T", with: " "))")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    if let rev = overview.overview?.revision {
                        Text("· v\(rev)")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

struct ActivityShareSheet: UIViewControllerRepresentable {
    let items: [Any]

    func makeUIViewController(context: Context) -> UIActivityViewController {
        UIActivityViewController(activityItems: items, applicationActivities: nil)
    }

    func updateUIViewController(_ uiViewController: UIActivityViewController, context: Context) {}
}

struct ShareURLItem: Identifiable {
    let id = UUID()
    let url: URL
}
