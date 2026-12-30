import AppKit
import SwiftUI

final class MainWindow: NSObject, NSWindowDelegate {
    private let model: AppModel
    private let router: Router
    private let options: Options
    private let openSetup: () -> Void
    private let showMeeting: () -> Void
    private(set) var window: NSWindow?

    init(model: AppModel, router: Router, options: Options, openSetup: @escaping () -> Void,
         showMeeting: @escaping () -> Void) {
        (self.model, self.router, self.options) = (model, router, options)
        (self.openSetup, self.showMeeting) = (openSetup, showMeeting)
    }

    func open(_ page: Page?) {
        if let page { router.page = page }
        let window = window ?? build()
        self.window = window
        model.isWindowClosed = false
        if options.isShot {
            window.orderBack(nil)                // for pictures: never in the user's way, never active
            return
        }
        NSApp.setActivationPolicy(.regular)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate()
    }

    private func setTitle(_ title: String) { window?.title = title }

    func close() { window?.performClose(nil) }

    private func build() -> NSWindow {
        let host = NSHostingController(rootView: RootView(model: model, router: router, openSetup: openSetup,
                                                         showMeeting: showMeeting, setTitle: { [weak self] in self?.setTitle($0) }))
        host.sceneBridgingOptions = .toolbars
        host.sizingOptions = []
        let window = options.isShot ? ShotWindow(contentViewController: host) : NSWindow(contentViewController: host)
        window.styleMask = [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView]
        window.title = router.title
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true     // the page's own colours reach the top
        window.titlebarSeparatorStyle = .none
        window.toolbarStyle = .unified
        window.contentMinSize = CGSize(width: 720, height: 540)     // all pages fit in the sidebar
        window.isReleasedWhenClosed = false
        window.delegate = self
        let room = NSScreen.main?.visibleFrame.size ?? CGSize(width: 1280, height: 800)
        let wanted = options.size ?? CGSize(width: 1180, height: 780)
        window.setContentSize(options.isShot ? wanted :
            CGSize(width: min(wanted.width, room.width - 40), height: min(wanted.height, room.height - 40)))
        if !options.isShot, options.size == nil, window.setFrameUsingName("NovaMain") {} else { window.center() }
        if !options.isShot { window.setFrameAutosaveName("NovaMain") }
        return window
    }

    func windowWillClose(_ notification: Notification) {
        model.isWindowClosed = true
        NSApp.setActivationPolicy(.accessory)
    }
}

/// Development only: drawn as the active window while it lies behind everything, so a picture shows what the user sees.
final class ShotWindow: NSWindow {
    override var isKeyWindow: Bool { true }
    override var isMainWindow: Bool { true }
    @objc func hasKeyAppearance() -> Bool { true }
    @objc func hasMainAppearance() -> Bool { true }
    @objc(_hasActiveAppearance) func hasActiveAppearance() -> Bool { true }
    /// A picture may be taller than the screen.
    override func constrainFrameRect(_ frameRect: NSRect, to screen: NSScreen?) -> NSRect { frameRect }
}
