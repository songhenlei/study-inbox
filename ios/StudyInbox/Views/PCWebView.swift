import SwiftUI
import WebKit

@MainActor
final class PCWebViewController: ObservableObject {
    @Published var canGoBack = false
    @Published var isLoading = false
    @Published var errorMessage: String?

    weak var webView: WKWebView?

    func goBack() {
        webView?.goBack()
    }

    func reload(url: URL) {
        errorMessage = nil
        if let webView {
            if webView.url == nil {
                webView.load(URLRequest(url: url))
            } else {
                webView.reload()
            }
        }
    }
}

struct PCWebView: View {
    @AppStorage("pcAddress") private var address = ""
    @Environment(\.dismiss) private var dismiss
    @StateObject private var controller = PCWebViewController()

    private var targetURL: URL? {
        PCClient.webURL(from: address)
    }

    var body: some View {
        NavigationStack {
            Group {
                if let url = targetURL {
                    ZStack {
                        PCWebBrowser(url: url, controller: controller)
                            .ignoresSafeArea(edges: .bottom)

                        if controller.isLoading {
                            VStack {
                                ProgressView()
                                    .padding(12)
                                    .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 10))
                                Spacer()
                            }
                            .padding(.top, 16)
                        }

                        if let error = controller.errorMessage {
                            VStack(spacing: 12) {
                                Image(systemName: "wifi.exclamationmark")
                                    .font(.largeTitle)
                                    .foregroundStyle(.orange)
                                Text("加载失败")
                                    .font(.headline)
                                Text(error)
                                    .font(.footnote)
                                    .foregroundStyle(.secondary)
                                    .multilineTextAlignment(.center)
                                Button("重新加载") {
                                    controller.reload(url: url)
                                }
                                .buttonStyle(.borderedProminent)
                            }
                            .padding(24)
                            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 14))
                            .padding(24)
                        }
                    }
                } else {
                    ContentUnavailableView {
                        Label("未配置电脑地址", systemImage: "desktopcomputer.trianglebadge.exclamationmark")
                    } description: {
                        Text("请先前往「设置」填写电脑根地址（例如 http://192.168.1.8:8789），再来打开电脑端完整视图。")
                    }
                }
            }
            .navigationTitle("电脑端完整视图")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button("关闭") { dismiss() }
                }
                if let url = targetURL {
                    ToolbarItemGroup(placement: .topBarTrailing) {
                        Button {
                            controller.goBack()
                        } label: {
                            Image(systemName: "chevron.left")
                        }
                        .disabled(!controller.canGoBack)

                        Button {
                            controller.reload(url: url)
                        } label: {
                            Image(systemName: "arrow.clockwise")
                        }
                    }
                }
            }
        }
    }
}

private struct PCWebBrowser: UIViewRepresentable {
    let url: URL
    let controller: PCWebViewController

    func makeCoordinator() -> Coordinator {
        Coordinator(controller: controller)
    }

    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        let web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = context.coordinator
        web.uiDelegate = context.coordinator
        web.allowsBackForwardNavigationGestures = true
        controller.webView = web
        web.load(URLRequest(url: url))
        return web
    }

    func updateUIView(_ uiView: WKWebView, context: Context) {
        controller.webView = uiView
    }

    @MainActor
    final class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate {
        let controller: PCWebViewController

        init(controller: PCWebViewController) {
            self.controller = controller
        }

        func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
            controller.isLoading = true
            controller.errorMessage = nil
            controller.canGoBack = webView.canGoBack
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            controller.isLoading = false
            controller.canGoBack = webView.canGoBack
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            if (error as? URLError)?.code == .cancelled { return }
            controller.isLoading = false
            controller.canGoBack = webView.canGoBack
            controller.errorMessage = "无法打开电脑端网页，请确认电脑端服务正在运行且同一局域网或 Tailscale 可访问。"
        }

        func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
            if (error as? URLError)?.code == .cancelled { return }
            controller.isLoading = false
            controller.canGoBack = webView.canGoBack
            controller.errorMessage = "页面加载中断，请点击右上角重试。"
        }

        func webView(
            _ webView: WKWebView,
            createWebViewWith configuration: WKWebViewConfiguration,
            for navigationAction: WKNavigationAction,
            windowFeatures: WKWindowFeatures
        ) -> WKWebView? {
            if navigationAction.targetFrame == nil {
                webView.load(navigationAction.request)
            }
            return nil
        }
    }
}
