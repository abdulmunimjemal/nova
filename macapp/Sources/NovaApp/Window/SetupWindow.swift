import AppKit
import WebKit

/// First-run setup is still the engine's own page (novakit/ui/web/setup.html), shown in a plain window.
final class SetupWindow: NSObject, WKNavigationDelegate, NSWindowDelegate {
    private let model: AppModel
    private let isShot: Bool
    private let finished: () -> Void
    private var window: NSWindow?
    private var port = 0

    init(model: AppModel, isShot: Bool = false, finished: @escaping () -> Void) {
        (self.model, self.isShot, self.finished) = (model, isShot, finished)
    }

    var windowNumber: Int? { window?.windowNumber }

    func open() {
        guard let (port, token) = model.api.folder.connection(),
              // The token travels in the fragment, which is never sent to a server.
              let url = URL(string: "http://127.0.0.1:\(port)/setup.html?native=1\(isShot ? "&shot=1" : "")#token=\(token)")
        else { return model.show("Nova is not running.", isProblem: true) }
        self.port = port
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        let web = WKWebView(frame: CGRect(x: 0, y: 0, width: 900, height: 680), configuration: config)
        web.navigationDelegate = self
        web.load(URLRequest(url: url))
        let window = window ?? NSWindow(contentRect: web.frame, styleMask: [.titled, .closable, .resizable],
                                        backing: .buffered, defer: false)
        window.title = "Set Up Nova"
        window.isReleasedWhenClosed = false
        window.contentView = web
        window.contentMinSize = CGSize(width: 720, height: 520)
        window.delegate = self
        if !window.isVisible { window.center() }
        self.window = window
        if isShot { return window.orderBack(nil) }
        NSApp.setActivationPolicy(.regular)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate()
    }

    func windowWillClose(_ notification: Notification) {
        window?.contentView = nil
        NSApp.setActivationPolicy(.accessory)
    }

    /// Only the engine's setup page stays here. Its way back to the web window opens the real window instead,
    /// and outside links go to the browser.
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction) async -> WKNavigationActionPolicy {
        guard let url = action.request.url else { return .cancel }
        if url.host() == "127.0.0.1", url.port == port {
            if url.path().hasSuffix("setup.html") { return .allow }
            window?.close()
            finished()
            return .cancel
        }
        if ["http", "https", "mailto"].contains(url.scheme ?? "") { NSWorkspace.shared.open(url) }
        return url.scheme == "about" ? .allow : .cancel
    }
}
