import AppKit

/// Lets clicks through the empty parts of a floating window. The window is larger than its glass so it has room to
/// grow; it takes the mouse only over the glass. Watching mouse moves needs no permission, and while the pointer is
/// inside, a slow timer sees it leave.
final class GlassReach {
    private weak var window: NSWindow?
    private let glass: () -> CGRect
    private let slack: CGFloat
    private let isHeld: () -> Bool
    private let changed: (Bool) -> Void
    private var monitors: [Any?] = []
    private var timer: Timer?
    private(set) var isInside = false

    /// `glass` is in the window's SwiftUI coordinates, and the pointer leaves it only `slack` points outside; nothing
    /// changes while `isHeld`.
    init(_ window: NSWindow, glass: @escaping () -> CGRect, slack: CGFloat = 10, isHeld: @escaping () -> Bool,
         changed: @escaping (Bool) -> Void) {
        (self.window, self.glass, self.slack, self.isHeld, self.changed) = (window, glass, slack, isHeld, changed)
        window.ignoresMouseEvents = true
        monitors = [
            NSEvent.addGlobalMonitorForEvents(matching: .mouseMoved) { [weak self] _ in
                MainActor.assumeIsolated { self?.pointerMoved() }
            },
            // The global one is silent while Nova's own window is the active one.
            NSEvent.addLocalMonitorForEvents(matching: .mouseMoved) { [weak self] event in
                self?.pointerMoved()
                return event
            },
        ]
    }

    private func pointerMoved() {
        guard let window, window.isVisible, !isHeld(), NSEvent.pressedMouseButtons == 0 else { return }
        look(at: NSEvent.mouseLocation)
    }

    /// Takes the mouse when `point`, in screen coordinates, is over the glass.
    func look(at point: CGPoint) {
        guard let window else { return }
        let reach: CGFloat = isInside ? slack : 3             // forgiving on the way out
        let now = window.onScreen(glass()).insetBy(dx: -reach, dy: -reach).contains(point)
        guard now != isInside else { return }
        isInside = now
        window.ignoresMouseEvents = !now
        changed(now)
        timer?.invalidate()
        timer = now ? Timer.scheduledTimer(withTimeInterval: 0.15, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.pointerMoved() }
        } : nil
    }

    /// The window went away or lets go of the keyboard: start again from the outside.
    func reset() {
        timer?.invalidate()
        timer = nil
        window?.ignoresMouseEvents = true
        if isInside { isInside = false; changed(false) }
    }
}

extension NSWindow {
    /// A frame in this window's SwiftUI coordinates (from the top left), on the screen.
    func onScreen(_ glass: CGRect) -> CGRect {
        CGRect(x: frame.minX + glass.minX, y: frame.maxY - glass.maxY, width: glass.width, height: glass.height)
    }
}
