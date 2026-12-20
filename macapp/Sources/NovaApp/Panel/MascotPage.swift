import AppKit
import WebKit

/// The mascot: the very page the old overlay shows (novakit/ui/overlay/nova.html, copied into the app when it is
/// built), in a clear web view. The page draws at most 30 times a second, and 10 while asleep.
final class MascotPage: NSView, WKNavigationDelegate, WKScriptMessageHandler {
    /// Where the character is, from the top left of the view. The page reports it as it moves.
    private(set) var character = CGRect(x: 70, y: 10, width: 80, height: 92)
    private let web: WKWebView
    private var isReady = false
    /// What the page should show. Sent whole once it has loaded, then as it changes.
    private var wanted: [String: JSONValue] = [:]

    init() {
        let config = WKWebViewConfiguration()
        config.preferences.inactiveSchedulingPolicy = .none       // the panel is never the active window
        web = WKWebView(frame: CGRect(origin: .zero, size: MascotPlace.size), configuration: config)
        super.init(frame: web.frame)
        config.userContentController.add(Weak(self), name: "nova")
        web.setValue(false, forKey: "drawsBackground")
        web.underPageBackgroundColor = .clear
        web.navigationDelegate = self
        web.autoresizingMask = [.width, .height]
        web.setAccessibilityElement(false)
        addSubview(web)
        if let file = Bundle.main.url(forResource: "nova", withExtension: "html") { web.loadFileURL(file, allowingReadAccessTo: file) }
    }

    required init?(coder: NSCoder) { nil }
    override var isFlipped: Bool { true }                    // the page counts from the top

    /// Hand the page some of: state, level, caption, alarm, mode, hover, drag.
    func apply(_ change: [String: JSONValue]) {
        wanted.merge(change) { $1 }
        if isReady { send(change) }
    }

    /// Development: keep drawing in a window that lies behind all others. Otherwise WebKit rightly rests.
    func drawsWhenCovered() { web.setValue(false, forKey: "windowOcclusionDetectionEnabled") }

    private func send(_ change: [String: JSONValue]) {
        guard let data = try? JSONEncoder().encode(change) else { return }
        web.evaluateJavaScript("window.nova && window.nova.apply(\(String(decoding: data, as: UTF8.self)));")
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        isReady = true
        send(wanted)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        isReady = false
        webView.reload()
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let hit = (message.body as? [String: Any])?["hit"] as? [Double], hit.count == 4 else { return }
        character = CGRect(x: hit[0], y: hit[1], width: hit[2], height: hit[3])
    }

    /// The content controller keeps its handlers for good; this keeps it from keeping the view.
    private final class Weak: NSObject, WKScriptMessageHandler {
        private weak var page: MascotPage?
        init(_ page: MascotPage) { self.page = page }
        func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
            page?.userContentController(controller, didReceive: message)
        }
    }
}
