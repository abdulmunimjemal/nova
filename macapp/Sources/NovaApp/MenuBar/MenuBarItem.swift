import AppKit
import SwiftUI

/// The sparkle in the menu bar. Click: what Nova is doing and a box to type in. Right-click: the menu.
final class MenuBarItem: NSObject, NSMenuDelegate {
    private let model: AppModel
    private let open: (Page?) -> Void
    private let showMeeting: () -> Void
    private let openSetup: () -> Void
    private let quit: () -> Void
    private let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    private var box: BoxPanel?
    private var previousVersion: String?

    init(model: AppModel, open: @escaping (Page?) -> Void, showMeeting: @escaping () -> Void,
         openSetup: @escaping () -> Void, quit: @escaping () -> Void) {
        (self.model, self.open, self.showMeeting) = (model, open, showMeeting)
        (self.openSetup, self.quit) = (openSetup, quit)
        super.init()
        item.button?.target = self
        item.button?.action = #selector(clicked)
        item.button?.sendAction(on: [.leftMouseUp, .rightMouseUp])
        item.button?.setAccessibilityLabel("Nova")
        follow()
    }

    private func follow() {
        withObservationTracking { paint() } onChange: { [weak self] in
            Task { @MainActor in self?.follow() }
        }
    }

    private func paint() {
        let isOn = model.isOnline && model.listening != .paused
        item.button?.image = Self.icon(isFilled: isOn, isFaint: !model.isOnline, hasDot: model.meeting.phase == .offered)
        item.button?.toolTip = tooltip
    }

    private var tooltip: String {
        if !model.isOnline { return "Nova is not running" }
        if model.meeting.phase == .offered { return "Nova can help in this call" }
        return switch model.listening {
        case .on: "Nova"
        case .everything: "Nova: listening to everything"
        case .paused: "Nova: listening paused"
        }
    }

    /// Filled while listening, outlined while paused, faint while Nova is not running.
    /// The dot: a call is going on and Nova can help.
    static func icon(isFilled: Bool, isFaint: Bool, hasDot: Bool = false) -> NSImage {
        let image = NSImage(size: CGSize(width: 18, height: 18), flipped: true) { _ in
            guard let context = NSGraphicsContext.current?.cgContext else { return false }
            let colour = CGColor(gray: 0, alpha: isFaint ? 0.45 : 1)
            context.setFillColor(colour)
            context.setStrokeColor(colour)
            context.setLineWidth(1.25)
            context.setLineJoin(.round)
            context.addPath(Sparkle.path(center: CGPoint(x: 8, y: 9.6), radius: 6.9).cgPath)
            context.drawPath(using: isFilled ? .fill : .stroke)
            if hasDot { context.addEllipse(in: CGRect(x: 11.8, y: 1, width: 5.4, height: 5.4)) }
            else { context.addPath(Sparkle.path(center: CGPoint(x: 14.3, y: 3.4), radius: 2.9, pinch: 0.2).cgPath) }
            context.fillPath()
            return true
        }
        image.isTemplate = true
        return image
    }

    @objc private func clicked() {
        let event = NSApp.currentEvent
        if event?.type == .rightMouseUp || event?.modifierFlags.contains(.control) == true {
            closeBox()
            let menu = makeMenu()
            item.menu = menu                    // shows it in place; cleared again when it closes
            item.button?.performClick(nil)
        } else if box?.isVisible == true {
            closeBox()
        } else {
            openBox()
        }
    }

    /// The box under the icon, or centred under the menu bar when the icon is hidden or behind the notch.
    func openBox() {
        closeBox()
        let view = BoxView(model: model,
                           showMeeting: { [weak self] in self?.closeBox(); self?.showMeeting() },
                           open: { [weak self] in self?.closeBox(); self?.open($0) },
                           quit: { [weak self] in self?.closeBox(); self?.quit() },
                           close: { [weak self] in self?.closeBox() })
        let panel = BoxPanel(view) { [weak self] in self?.closeBox() }
        let screen = item.button?.window?.screen ?? NSScreen.main
        guard let area = screen?.visibleFrame else { return }
        let icon = item.button.flatMap { isIconInSight($0) ? $0.window?.frame : nil }
        panel.place(under: icon?.midX ?? area.midX, in: area)
        panel.makeKeyAndOrderFront(nil)
        box = panel
    }

    /// The box is let go of, not only hidden: a hidden one would go on asking the engine what is new.
    private func closeBox() {
        let shown = box
        box = nil
        shown?.orderOut(nil)
    }

    private func isIconInSight(_ button: NSStatusBarButton) -> Bool {
        guard let window = button.window, window.occlusionState.contains(.visible), let screen = window.screen else { return false }
        let icon = window.convertToScreen(button.convert(button.bounds, to: nil))
        guard icon.width > 0, screen.frame.contains(CGPoint(x: icon.midX, y: icon.midY)) else { return false }
        guard let left = screen.auxiliaryTopLeftArea, let right = screen.auxiliaryTopRightArea else { return true }
        return icon.maxX <= left.maxX || icon.minX >= right.minX
    }

    func menuDidClose(_ menu: NSMenu) { item.menu = nil }

    // MARK: The menu

    private func makeMenu() -> NSMenu {
        let menu = NSMenu()
        menu.autoenablesItems = false
        menu.delegate = self
        let isOn = model.isOnline
        if !isOn { add("Nova is not running", to: menu, isEnabled: false) { _ in } }
        addMeeting(to: menu)
        add("Open Nova", to: menu) { $0.open(nil) }
        menu.addItem(.separator())
        add("Morning brief now", to: menu, isEnabled: isOn) { $0.model.briefNow() }
        add(model.listening == .paused ? "Resume listening" : "Pause listening", to: menu, isEnabled: isOn) {
            $0.model.togglePause()
        }
        add("Listen to everything", to: menu, isEnabled: isOn && model.listening != .paused) {
            $0.model.toggleEverything()
        }.state = model.listening == .everything ? .on : .off
        menu.addItem(.separator())
        add("Settings\u{2026}", to: menu) { $0.open(.settings) }
        add("History", to: menu) { $0.open(.history) }
        add("Set Up Nova\u{2026}", to: menu, isEnabled: isOn) { $0.openSetup() }
        add("Check for Updates\u{2026}", to: menu, isEnabled: isOn) { $0.checkForUpdates() }
        if let previousVersion {
            add("Go back to Nova \(previousVersion)\u{2026}", to: menu, isEnabled: isOn) { $0.goBack(to: previousVersion) }
        }
        menu.addItem(.separator())
        add("Quit Nova", to: menu) { $0.quit() }
        Task {
            await model.refreshStatus()
            let update: UpdateReply? = try? await model.api.get("update")
            previousVersion = update?.canRollback == true ? update?.previous : nil     // in the next menu
        }
        return menu
    }

    /// While a call goes on: what can be done in it, also after the offer has left the screen.
    private func addMeeting(to menu: NSMenu) {
        guard model.isOnline else { return }
        switch model.meeting.phase {
        case .offered:
            add("Help in this call", to: menu) { $0.model.meeting.command(.start) }
            add("Notes only for this call", to: menu) { $0.model.meeting.command(.notesOnly) }
        case .live, .paused, .ending:
            add("Show meeting panel", to: menu) { $0.showMeeting() }
            if model.meeting.phase == .paused { add("Resume meeting", to: menu) { $0.model.meeting.command(.resume) } }
            if model.meeting.phase == .live { add("Pause meeting", to: menu) { $0.model.meeting.command(.pause) } }
            add("End and write notes", to: menu) { $0.model.meeting.command(.end) }
        default: return
        }
        menu.addItem(.separator())
    }

    @discardableResult
    private func add(_ title: String, to menu: NSMenu, isEnabled: Bool = true,
                     action: @escaping (MenuBarItem) -> Void) -> NSMenuItem {
        let entry = actionItem(title) { [weak self] in self.map(action) }
        entry.isEnabled = isEnabled
        menu.addItem(entry)
        return entry
    }

    private func checkForUpdates() {
        Task {
            do {
                let reply: Reply = try await model.api.send("POST", "update/check", timeout: 60)
                if reply.available == true { openBox() }
                else { alert(reply.ok == true ? "Nova is up to date." : reply.error ?? "Nova could not check for updates.") }
            } catch { alert(error.localizedDescription) }
        }
    }

    private func goBack(to version: String) {
        let question = NSAlert()
        question.messageText = "Go back to Nova \(version)?"
        question.informativeText = "Nova returns to the version you had before the last update. Restart Nova afterwards."
        question.addButton(withTitle: "Go back")
        question.addButton(withTitle: "Cancel")
        NSApp.activate()
        guard question.runModal() == .alertFirstButtonReturn else { return }
        Task {
            let reply: Reply? = try? await model.api.send("POST", "update/rollback", timeout: 120)
            alert(reply?.message ?? (reply?.ok == true ? "Done." : "Nothing changed."))
        }
    }

    private func alert(_ text: String) {
        let alert = NSAlert()
        alert.messageText = text
        NSApp.activate()
        alert.runModal()
    }
}

/// The box's window: clear, so the box draws its own glass. It takes the keyboard without making Nova the active app,
/// and goes away when something else is clicked.
final class BoxPanel: NSPanel, NSWindowDelegate {
    private let host: NSHostingController<BoxView>
    private let dismissed: () -> Void

    init(_ view: BoxView, dismissed: @escaping () -> Void) {
        self.dismissed = dismissed
        host = NSHostingController(rootView: view)
        host.sizingOptions = .preferredContentSize
        super.init(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        contentViewController = host
        isOpaque = false
        backgroundColor = .clear
        title = "Nova command box"
        isFloatingPanel = true
        level = .statusBar
        hidesOnDeactivate = false
        isReleasedWhenClosed = false
        animationBehavior = .utilityWindow
        collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
        delegate = self
    }

    override var canBecomeKey: Bool { true }

    /// The top stays where it is while the list of steps grows.
    override func setFrame(_ frame: CGRect, display: Bool) {
        var next = frame
        if isVisible { next.origin.y = self.frame.maxY - frame.height }
        super.setFrame(next, display: display)
    }

    func place(under x: CGFloat, in area: CGRect) {
        setContentSize(host.view.fittingSize)
        let left = min(max(x - frame.width / 2, area.minX + 8), area.maxX - frame.width - 8)
        setFrameTopLeftPoint(CGPoint(x: left, y: area.maxY - 6))
    }

    func windowDidResignKey(_ notification: Notification) { dismissed() }
}

/// A menu item that runs a closure.
func actionItem(_ title: String, key: String = "", run: @escaping () -> Void) -> NSMenuItem {
    let target = ActionTarget(run)
    let item = NSMenuItem(title: title, action: #selector(ActionTarget.fire), keyEquivalent: key)
    item.target = target
    item.representedObject = target              // the item keeps its target alive
    return item
}

private final class ActionTarget: NSObject {
    private let run: () -> Void
    init(_ run: @escaping () -> Void) { self.run = run }
    @objc func fire() { run() }
}

/// The four-point sparkle on Nova's menu bar icon.
nonisolated enum Sparkle {
    static func path(center: CGPoint, radius r: CGFloat, pinch: CGFloat = 0.16) -> Path {
        let k = r * pinch, (x, y) = (center.x, center.y)
        var path = Path()
        path.move(to: CGPoint(x: x, y: y - r))
        path.addQuadCurve(to: CGPoint(x: x + r, y: y), control: CGPoint(x: x + k, y: y - k))
        path.addQuadCurve(to: CGPoint(x: x, y: y + r), control: CGPoint(x: x + k, y: y + k))
        path.addQuadCurve(to: CGPoint(x: x - r, y: y), control: CGPoint(x: x - k, y: y + k))
        path.addQuadCurve(to: CGPoint(x: x, y: y - r), control: CGPoint(x: x - k, y: y - k))
        return path
    }
}
