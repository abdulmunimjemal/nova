import AppKit
import SwiftUI

/// The floating mascot: drag it anywhere, double click it for the window, right click it for a menu. Everything but
/// the character lets the mouse through. It behaves like novakit/ui/overlay/nova_overlay.py, and while Nova works it
/// offers a Stop button beside it.
final class MascotPanel: NSObject {
    private let model: AppModel
    private let page = MascotPage()
    private let panel: NSPanel
    private let stop = StopState()
    private let openWindow: () -> Void
    private let openBox: () -> Void
    private var reach: GlassReach?
    private var isPressed = false
    private var hiddenUntil: Date?

    init(model: AppModel, capturable: Bool, openWindow: @escaping () -> Void, openBox: @escaping () -> Void) {
        (self.model, self.openWindow, self.openBox) = (model, openWindow, openBox)
        panel = QuietPanel(contentRect: CGRect(origin: .zero, size: MascotPlace.size),
                           styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        super.init()
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.hidesOnDeactivate = false
        panel.isFloatingPanel = true
        panel.level = .statusBar                 // after isFloatingPanel, which resets it
        panel.collectionBehavior = [.canJoinAllSpaces, .stationary, .fullScreenAuxiliary, .ignoresCycle]
        panel.animationBehavior = .none
        panel.isReleasedWhenClosed = false
        panel.isMovable = false                  // moved here, so it can be kept on the screen
        // Nova looks at the screen to work; its own mascot stays out of those pictures unless the user wants it in.
        panel.sharingType = capturable ? .readOnly : .none
        panel.title = "Nova"
        let grip = Grip(frame: page.bounds)
        grip.owner = self
        grip.autoresizingMask = [.width, .height]
        page.addSubview(grip)
        let button = NSHostingView(rootView: StopButton(state: stop) { model.stop() })
        button.frame = StopButton.frame
        page.addSubview(button)
        panel.contentView = page
        reach = GlassReach(panel, glass: { [weak self] in self?.reachable ?? .zero }, slack: 3,
                           isHeld: { [weak self] in self?.isPressed ?? true },
                           changed: { [weak self] in self?.pointer(isOver: $0) })
        NotificationCenter.default.addObserver(self, selector: #selector(place),
                                               name: NSApplication.didChangeScreenParametersNotification, object: nil)
        place()
        follow()
    }

    /// The mascot's character on the screen, for windows that open beside it. Nothing while it is hidden.
    var frame: CGRect? { panel.isVisible ? panel.onScreen(page.character) : nil }

    // MARK: What it shows

    /// What the engine writes to the app goes to the page as it is.
    func take(_ line: EnginePipe.Line) {
        switch line {
        case .mood(let mood): page.apply(["state": .string(mood.rawValue)])
        case .level(let level): page.apply(["level": .number(level)])
        case .caption(let text): page.apply(["caption": .string(text)])
        case .alarm(let text): page.apply(["alarm": .string(text)])
        case .mode(let isActive): page.apply(["mode": isActive ? "active" : "passive"])
        case .talk(let start, let every, let levels):
            page.apply(["talk": .object(["in": .number(start), "every": .number(every),
                                         "levels": .array(levels.map { .number($0) })])])
        case .feel(let name): page.apply(["feel": .string(name)])
        case .look(let look): page.apply(["look": look])
        case .show: show()
        case .quit: break
        }
    }

    /// Without the engine's pipe the event stream says what Nova does.
    private func follow() {
        withObservationTracking {
            updateVisibility()
            stop.isShown = (reach?.isInside ?? false) && model.moment.canStop
            if !model.hasPipe {
                page.apply(["state": .string(model.moment.mood.rawValue),
                            "mode": model.listening == .everything ? "active" : "passive"])
            }
            panel.contentView?.setAccessibilityElement(true)
            panel.contentView?.setAccessibilityLabel("Nova, \(model.stateText)")
        } onChange: { [weak self] in
            Task { @MainActor in self?.follow() }
        }
    }

    /// On screen while Nova runs; gone when it does not, and while the user asked for an hour without it.
    private func updateVisibility() {
        let isRunning = model.link == .online || model.hasPipe
        if isRunning, hiddenUntil.map({ $0 < .now }) ?? true {
            if !panel.isVisible { panel.orderFrontRegardless() }
        } else if panel.isVisible {
            reach?.reset()
            panel.orderOut(nil)
        }
    }

    func show() {
        hiddenUntil = nil
        updateVisibility()
    }

    private func hide(for seconds: Double) {
        hiddenUntil = .now + seconds
        updateVisibility()
        Task { [weak self] in
            try? await Task.sleep(for: .seconds(seconds + 1))
            self?.updateVisibility()
        }
    }

    // MARK: The mouse

    /// The character, and with it the Stop button once that shows.
    private var reachable: CGRect {
        stop.isShown ? page.character.union(StopButton.frame) : page.character
    }

    private func pointer(isOver: Bool) {
        page.apply(["hover": .bool(isOver)])
        stop.isShown = isOver && model.moment.canStop
        (isOver ? NSCursor.openHand : .arrow).set()
    }

    fileprivate func press(_ event: NSEvent) {
        if event.clickCount >= 2 { return openWindow() }
        let start = NSEvent.mouseLocation, origin = panel.frame.origin
        var isDragging = false
        isPressed = true
        defer { isPressed = false }
        while let next = panel.nextEvent(matching: [.leftMouseDragged, .leftMouseUp]) {
            let now = NSEvent.mouseLocation, step = CGSize(width: now.x - start.x, height: now.y - start.y)
            if !isDragging, hypot(step.width, step.height) >= 3 {
                isDragging = true
                page.apply(["drag": true])
                NSCursor.closedHand.set()
            }
            if isDragging { panel.setFrameOrigin(CGPoint(x: origin.x + step.width, y: origin.y + step.height)) }
            if next.type == .leftMouseUp { break }
        }
        guard isDragging else { return }
        page.apply(["drag": false])
        NSCursor.openHand.set()
        keepPlace()
    }

    fileprivate func menu() -> NSMenu {
        let menu = NSMenu()
        menu.autoenablesItems = false
        func add(_ title: String, _ action: @escaping (MascotPanel) -> Void) {
            menu.addItem(actionItem(title) { [weak self] in self.map(action) })
        }
        add("Type to Nova") { $0.openBox() }
        add(model.listening == .paused ? "Resume listening" : "Pause listening") { $0.model.togglePause() }
        menu.items.last?.isEnabled = model.isOnline
        menu.addItem(.separator())
        add("Move back to top") { $0.resetPlace() }
        add("Hide for an hour") { $0.hide(for: 3600) }
        return menu
    }

    // MARK: Its place

    private var screens: [MascotPlace.Screen] {
        NSScreen.screens.map {
            let id = $0.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? Int ?? 0
            return .init(id: id, name: $0.localizedName, frame: $0.frame, visible: $0.visibleFrame,
                         notch: $0.safeAreaInsets.top)
        }
    }

    @objc private func place() {
        guard !isPressed else { return }
        panel.setFrame(MascotPlace.frame(.load(model.api.folder.mascotPlace), on: screens), display: true)
    }

    private func keepPlace() {
        let screens = screens
        guard let screen = MascotPlace.screen(for: panel.frame, of: screens) else { return }
        panel.setFrame(MascotPlace.clamp(panel.frame.origin, to: screen), display: true)
        MascotPlace(frame: panel.frame, on: screen, primaryHeight: screens[0].frame.height)
            .save(model.api.folder.mascotPlace)
    }

    private func resetPlace() {
        try? FileManager.default.removeItem(at: model.api.folder.mascotPlace)
        place()
    }
}

/// Never the active window.
private final class QuietPanel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

/// Lies over the page and takes the mouse. The window only accepts it while the pointer is over the character.
private final class Grip: NSView {
    weak var owner: MascotPanel?

    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override func shouldDelayWindowOrdering(for event: NSEvent) -> Bool { true }
    override func mouseDown(with event: NSEvent) { owner?.press(event) }
    override func menu(for event: NSEvent) -> NSMenu? { owner?.menu() }
}

/// Beside the mascot while Nova works and the pointer is there: a drop of glass that grows out of it.
private struct StopButton: View {
    let state: StopState
    let action: () -> Void
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    static let frame = CGRect(x: 154, y: 48, width: 40, height: 40)

    var body: some View {
        ZStack {
            if state.isShown {
                Button(action: action) {
                    IconView(.stop, size: 14).foregroundStyle(Palette.danger).frame(width: 30, height: 30).contentShape(.circle)
                }
                .buttonStyle(.plain)
                .novaGlass(.circle, isInteractive: true)
                .help("Stop")
                .accessibilityLabel("Stop")
                .transition(reduceMotion ? .opacity : .scale(scale: 0.3, anchor: .leading).combined(with: .opacity))
            }
        }
        .frame(width: Self.frame.width, height: Self.frame.height)
        .animation(.spring(duration: 0.3, bounce: 0.25), value: state.isShown)
    }
}

@Observable
private final class StopState { var isShown = false }
