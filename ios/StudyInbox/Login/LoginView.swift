import SwiftUI
import WebKit

@MainActor
enum WebSession {
    static var store: WKHTTPCookieStore { WKWebsiteDataStore.default().httpCookieStore }

    static func cookies() async -> [HTTPCookie] {
        await withCheckedContinuation { continuation in
            store.getAllCookies { continuation.resume(returning: $0) }
        }
    }

    static func restore(_ cookie: HTTPCookie) async {
        await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
            store.setCookie(cookie) { continuation.resume() }
        }
    }

    static func clear(_ platform: Platform) async {
        for cookie in await cookies() where platform.owns(host: cookie.domain) {
            await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
                store.delete(cookie) { continuation.resume() }
            }
        }
    }

    static func webView(_ platform: Platform) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        config.defaultWebpagePreferences.preferredContentMode = .desktop
        if platform == .yuketang {
            config.ignoresViewportScaleLimits = true
            let script = """
                if (location.hostname === 'www.yuketang.cn' && !/^\\/web(?:\\/|$)/.test(location.pathname)) {
                    const update = () => {
                        if (!document.head || !document.querySelector('a.loginweb, a#loginweb, a[href*="loginweb"]')) return;
                        const width = Math.min(screen.width, screen.height);
                        const scale = Math.min(1, width / 1200);
                        const content = 'width=1200,initial-scale=' + scale + ',minimum-scale=' + scale + ',maximum-scale=5,user-scalable=yes';
                        let tag = document.querySelector('meta[name="viewport"]');
                        if (tag && /user-scalable\\s*=\\s*no/i.test(tag.content)) tag.content = content;
                    };
                    new MutationObserver(update).observe(document, {childList:true, subtree:true, attributes:true, attributeFilter:['content']});
                    update();
                }
                """
            config.userContentController.addUserScript(WKUserScript(source: script, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        }
        let web = WKWebView(frame: .zero, configuration: config)
        web.customUserAgent = Platform.desktopUA
        return web
    }
}

struct LoginView: View {
    let platform: Platform
    let onSuccess: () async -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var ready = false
    @State private var finishing = false
    @State private var status = "请在平台页面登录"

    var body: some View {
        NavigationStack {
            VStack(spacing: 8) {
                Text(status).font(.footnote)
                LoginBrowser(platform: platform) { success, message in
                    ready = success
                    status = message
                }
                Button("完成登录") {
                    finishing = true
                    ready = false
                    Task {
                        await onSuccess()
                        dismiss()
                    }
                }
                .buttonStyle(.borderedProminent)
                .disabled(!ready || finishing)
                .padding(.bottom, 8)
            }
            .navigationTitle(platform.label)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("关闭") { dismiss() } } }
        }
    }
}

private struct LoginBrowser: UIViewRepresentable {
    let platform: Platform
    let update: (Bool, String) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(platform, update: update) }

    func makeUIView(context: Context) -> WKWebView {
        let web = WebSession.webView(platform)
        web.navigationDelegate = context.coordinator
        web.uiDelegate = context.coordinator
        context.coordinator.observeLogin(in: web)
        web.load(URLRequest(url: platform.login))
        return web
    }

    func updateUIView(_ uiView: WKWebView, context: Context) {}

    static func dismantleUIView(_ uiView: WKWebView, coordinator: Coordinator) {
        coordinator.stopObserving()
        uiView.navigationDelegate = nil
        uiView.uiDelegate = nil
        uiView.stopLoading()
    }

    @MainActor
    final class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate, WKHTTPCookieStoreObserver {
        let platform: Platform
        let update: (Bool, String) -> Void
        var hopped = false
        private weak var browser: WKWebView?
        private var urlObservation: NSKeyValueObservation?
        private var check: Task<Void, Never>?

        init(_ platform: Platform, update: @escaping (Bool, String) -> Void) {
            self.platform = platform
            self.update = update
        }

        // QR login may set a cookie or navigate via history.pushState after didFinish.
        func observeLogin(in webView: WKWebView) {
            guard platform == .yuketang else { return }
            browser = webView
            WebSession.store.add(self)
            urlObservation = webView.observe(\.url, options: [.new]) { [weak self] _, _ in
                Task { @MainActor in self?.checkBrowser() }
            }
        }

        func stopObserving() {
            check?.cancel()
            browser = nil
            urlObservation?.invalidate()
            if platform == .yuketang { WebSession.store.remove(self) }
        }

        func cookiesDidChange(in cookieStore: WKHTTPCookieStore) {
            checkBrowser()
        }

        private func checkBrowser() {
            if let browser, !browser.isLoading { checkLogin(in: browser) }
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            checkLogin(in: webView)
        }

        private func checkLogin(in webView: WKWebView) {
            check?.cancel()
            guard let url = webView.url else { return }
            check = Task {
                let cookies = await WebSession.cookies()
                guard !Task.isCancelled, webView.url == url else { return }
                let ready = platform.ready(at: url, cookies: cookies)
                if ready, platform == .yiban, url.host == "www.yiban.cn", !hopped {
                    hopped = true
                    webView.load(URLRequest(url: URL(string: "https://www.yooc.me/dashboard/mygroup")!))
                    return
                }
                update(ready, ready ? "已检测到登录，可以返回应用" : "请在平台页面登录")
            }
        }

        func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
            check?.cancel()
            update(false, "正在打开平台页面")
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            if (error as? URLError)?.code == .cancelled { return }
            check?.cancel()
            update(false, platform == .jw ? "请连接校园网或零信任" : "页面打开失败，请重试")
        }

        func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
            if (error as? URLError)?.code == .cancelled { return }
            check?.cancel()
            update(false, "页面加载中断，请关闭后重试")
        }

        func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                     for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
            if navigationAction.targetFrame == nil {
                webView.load(navigationAction.request)
            }
            return nil
        }
    }
}

@MainActor
final class HTMLLoader: NSObject, WKNavigationDelegate {
    private let web = WebSession.webView(.chaoxing)
    private var continuation: CheckedContinuation<(URL, String), Error>?
    private var timer: Task<Void, Never>?

    func load(_ url: URL) async throws -> (URL, String) {
        try await withTaskCancellationHandler {
            try Task.checkCancellation()
            return try await withCheckedThrowingContinuation { continuation in
                self.continuation = continuation
                web.navigationDelegate = self
                web.load(URLRequest(url: url))
                timer = Task { [weak self] in
                    do { try await Task.sleep(for: .seconds(20)) } catch { return }
                    self?.finish(.failure(URLError(.timedOut)))
                }
            }
        } onCancel: {
            Task { @MainActor in self.finish(.failure(CancellationError())) }
        }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard let url = webView.url, url.host == "mooc1.chaoxing.com" else {
            finish(.failure(FetchError.needs_reauth))
            return
        }
        webView.evaluateJavaScript("document.documentElement.outerHTML") { result, error in
            if let html = result as? String { self.finish(.success((url, html))) }
            else { self.finish(.failure(error ?? FetchError.error)) }
        }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        finish(.failure(error))
    }

    private func finish(_ result: Result<(URL, String), Error>) {
        guard let continuation else { return }
        self.continuation = nil
        timer?.cancel()
        web.stopLoading()
        continuation.resume(with: result)
    }
}
