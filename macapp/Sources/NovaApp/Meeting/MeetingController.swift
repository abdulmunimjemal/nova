import AppKit
import SwiftUI

/// A window that floats over the call and never becomes the active app's. It takes the keyboard only when the user
/// clicks into one of its text fields, and the call app stays the active one even then.
final class MeetingWindow: NSPanel {
    private(set) var takesKeyboard = false
    var onCancel: () -> Void = {}

    override var canBecomeKey: Bool { takesKeyboard }
    override var canBecomeMain: Bool { false }

    init(title: String, size: CGSize) {
        super.init(contentRect: CGRect(origin: .zero, size: size), styleMask: [.borderless, .nonactivatingPanel],
                   backing: .buffered, defer: false)
        isOpaque = false
        backgroundColor = .clear
        hasShadow = false                        // the glass draws its own
        hidesOnDeactivate = false
        isFloatingPanel = true
        level = .statusBar                       // after isFloatingPanel, which resets it
        collectionBehavior = [.canJoinAllSpaces, .stationary, .fullScreenAuxiliary, .ignoresCycle]
        animationBehavior = .none
        isReleasedWhenClosed = false
        self.title = title
    }

    override func sendEvent(_ event: NSEvent) {
        if event.type == .leftMouseDown, !takesKeyboard { takesKeyboard = wantsKeyboard(at: event.locationInWindow) }
        super.sendEvent(event)
    }

    /// Only text that can be written in asks for the keyboard; buttons and selectable text do not.
    func wantsKeyboard(at point: CGPoint) -> Bool {
        var view = contentView?.hitTest(contentView?.superview?.convert(point, from: nil) ?? point)
        while let here = view {
            if (here as? NSTextField)?.isEditable == true || (here as? NSTextView)?.isEditable == true { return true }
            view = here.superview
        }
        return false
    }

    override func resignKey() {
        super.resignKey()
        takesKeyboard = false
    }

    /// Escape gives the keyboard back to the app the user was in.
    override func cancelOperation(_ sender: Any?) { onCancel() }

    func releaseKeyboard() {
        guard isKeyWindow else { return takesKeyboard = false }
        makeFirstResponder(nil)
        takesKeyboard = false
        orderOut(nil)                            // the only way macOS hands it back; the window returns at once
        orderFrontRegardless()
    }
}

private struct PlacedOffer: View {
    let meeting: MeetingModel
    let state: MeetingState
    let answer: (MeetingModel.Command) -> Void
    let onFrame: (CGRect) -> Void

    var body: some View { OfferView(meeting: meeting, isBelowMascot: state.isOfferBelow, answer: answer, onFrame: onFrame) }
}

private struct PlacedBrief: View {
    let meeting: MeetingModel
    let state: MeetingState
    let actions: BriefActions
    let onFrame: (CGRect) -> Void

    var body: some View {
        if let brief = meeting.brief {
            MeetingBriefCard(brief: brief, isBelowMascot: state.isOfferBelow, actions: actions, close: meeting.putBriefAway, onFrame: onFrame)
        }
    }
}

/// Shows the meeting on screen: the brief before it, the offer, then the pill and the panel.
final class MeetingController: NSObject, NSWindowDelegate {
    let state = MeetingState()
    private let model: AppModel
    private var meeting: MeetingModel { model.meeting }
    private let options: Options
    private let openNotes: (Ref) -> Void
    /// Where the mascot is on the screen, if it shows.
    private let mascot: () -> CGRect?
    private let window: MeetingWindow
    private let offer: MeetingWindow
    private let brief: MeetingWindow
    private var glass = CGRect.zero
    private var offerGlass = CGRect.zero
    private var briefGlass = CGRect.zero
    private var reach: GlassReach?
    private var briefReach: GlassReach?
    private var offerReach: GlassReach?
    private var places: MeetingPlaces
    private var isPlacing = false
    private var settle: Task<Void, Never>?
    private var leaving: Task<Void, Never>?
    private var peeking: Task<Void, Never>?
    private var offerEnds: Task<Void, Never>?
    /// The meeting whose window the user put away, and the one whose offer has had its time.
    private var hidden: Int?
    private var offered: Int?
    private var seenCards: Set<Ref> = []
    private var seenIn = 0

    init(model: AppModel, options: Options, mascot: @escaping () -> CGRect?, openNotes: @escaping (Ref) -> Void) {
        (self.model, self.options, self.mascot, self.openNotes) = (model, options, mascot, openNotes)
        places = options.isShot ? MeetingPlaces() : .load(model.api.folder.meetingPlaces)
        window = MeetingWindow(title: "Nova in this call", size: CGSize(width: 680, height: 700))
        offer = MeetingWindow(title: "Nova can help", size: OfferView.size)
        brief = MeetingWindow(title: "Brief for your meeting", size: MeetingBriefCard.size)
        super.init()
        window.delegate = self
        window.onCancel = { [weak self] in self?.releaseKeyboard() }
        window.contentView = NSHostingView(rootView: MeetingView(
            meeting: meeting, state: state, actions: actions, onFrame: { [weak self] in self?.glass = $0 }))
        offer.contentView = NSHostingView(rootView: PlacedOffer(
            meeting: meeting, state: state, answer: { [weak self] in self?.answer($0) }, onFrame: { [weak self] in self?.offerGlass = $0 }))
        brief.contentView = NSHostingView(rootView: PlacedBrief(
            meeting: meeting, state: state, actions: BriefActions(open: actions.openLink, openMeeting: openNotes),
            onFrame: { [weak self] in self?.briefGlass = $0 }))
        if options.isShot {
            // For pictures: behind everything, with the mouse let through.
            for each in [window, offer, brief] { each.isFloatingPanel = false; each.level = .normal; each.ignoresMouseEvents = true }
        } else {
            reach = GlassReach(window, glass: { [weak self] in self?.glass ?? .zero }, isHeld: { false },
                               changed: { [weak self] in self?.hovered($0) })
            offerReach = GlassReach(offer, glass: { [weak self] in self?.offerGlass ?? .zero }, isHeld: { false },
                                    changed: { _ in })
            briefReach = GlassReach(brief, glass: { [weak self] in self?.briefGlass ?? .zero }, isHeld: { false },
                                    changed: { _ in })
        }
        hide(fromSharing: true)
        NotificationCenter.default.addObserver(self, selector: #selector(place),
                                               name: NSApplication.didChangeScreenParametersNotification, object: nil)
        place()
        follow()
        followSettings()
    }

    private var actions: MeetingWindowActions {
        MeetingWindowActions(
            setOpen: { [weak self] in self?.setOpen($0) },
            hide: { [weak self] in self?.hide() },
            setTextScale: { [weak self] in self?.set(textScale: $0) },
            releaseKeyboard: { [weak self] in self?.releaseKeyboard() },
            dragWidth: { [weak self] in self?.drag(width: $0, isOver: $1) },
            dragHeight: { [weak self] in self?.drag(height: $0, isOver: $1) },
            openNotes: { [weak self] in self?.openNotes($0); self?.hide() },
            openMeeting: { [weak self] in self?.openNotes($0) },
            openLink: { NSWorkspace.shared.open($0) })
    }

    var windowNumbers: [Int] { [brief, offer, window].filter(\.isVisible).map(\.windowNumber) }

    // MARK: Following the meeting

    private func follow() {
        withObservationTracking { update() } onChange: { [weak self] in
            Task { @MainActor in self?.follow() }
        }
    }

    private func update() {
        let serial = meeting.serial, phase = meeting.phase
        updateOffer(isOffered: phase == .offered, serial)
        updateBrief(isWanted: meeting.brief != nil && phase != .offered && !meeting.isOn)
        noticeCards()
        let isWanted = [.live, .paused, .ending, .writing, .done].contains(phase) && serial != hidden
        leaving?.cancel()
        if !isWanted { return vanish() }
        if !window.isVisible { place() }         // the mascot may have moved since
        show(window)
        if phase == .done { leave(after: meeting.notes == .writing ? nil : meeting.notes == nil ? 6 : state.isOpen ? 45 : 20) }
    }

    private func vanish() {
        guard window.isVisible else { return }
        window.orderOut(nil)
        reach?.reset()
        (state.peek, state.unseen, state.continues) = (nil, [], nil)
    }

    /// "Call ended" never stays until somebody closes it. It waits while the pointer is on it.
    private func leave(after seconds: Double?) {
        guard let seconds, !options.isShot else { return }
        let serial = meeting.serial
        leaving = Task { [weak self] in
            repeat { try? await Task.sleep(for: .seconds(seconds)) } while !Task.isCancelled && self?.state.isHovered == true
            if !Task.isCancelled { self?.hidden = serial; self?.vanish() }
        }
    }

    private func updateOffer(isOffered: Bool, _ serial: Int) {
        guard isOffered, offered != serial || offer.isVisible else {
            if !isOffered { offered = nil }
            offerEnds?.cancel()
            if offer.isVisible { offer.orderOut(nil); offerReach?.reset() }
            return
        }
        guard !offer.isVisible else { return }
        offered = serial
        placeOffer()
        show(offer)
        guard !options.isShot else { return }
        offerEnds = Task { [weak self] in
            try? await Task.sleep(for: .seconds(30))
            guard !Task.isCancelled else { return }
            self?.answerLater()                  // the dot in the menu bar stays
        }
    }

    /// The card before the meeting. The offer takes its place once the call is there.
    private func updateBrief(isWanted: Bool) {
        if !isWanted {
            if brief.isVisible { brief.orderOut(nil); briefReach?.reset() }
        } else if !brief.isVisible {
            placeBrief()
            show(brief)
        }
    }

    private func answer(_ command: MeetingModel.Command) {
        answerLater()
        meeting.command(command)
    }

    private func show(_ window: NSWindow) {
        if options.isShot { window.orderBack(nil) } else if !window.isVisible { window.orderFrontRegardless() }
    }

    /// New cards: one the user asked for opens the panel, one that came by itself shows on the pill for a moment.
    private func noticeCards() {
        if seenIn != meeting.serial { (seenIn, seenCards, state.unseen, state.peek) = (meeting.serial, [], [], nil) }
        for card in meeting.cards where !seenCards.contains(card.id) {
            seenCards.insert(card.id)
            guard !state.isOpen else { continue }
            if card.isAsked, card.isWorking {
                hidden = nil
                setOpen(true)
            } else if card.isWorking || card.arrived.timeIntervalSinceNow > -3 {
                state.unseen.insert(card.id)
                peek(card)
            }
        }
        if let peek = state.peek, !meeting.cards.contains(where: { $0.id == peek.id }) { state.peek = nil }
    }

    private func peek(_ card: LiveCard) {
        state.peek = card
        peeking?.cancel()
        peeking = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(500))
                guard let self, !Task.isCancelled else { return }
                let age = card.finished.map { Date.now.timeIntervalSince($0) } ?? 0
                if !self.state.isHovered, age > max(6, Follow.readingTime(words: card.text.leadWordCount)) {
                    if self.state.peek?.id == card.id { self.state.peek = nil }
                    return
                }
            }
        }
    }

    private func hovered(_ isInside: Bool) { state.isHovered = isInside }

    // MARK: What the user does with the window

    func setOpen(_ isOpen: Bool) {
        if isOpen { state.open(); state.unseen = [] } else { releaseKeyboard(); state.isOpen = false }
        remember { $0.isOpen = isOpen }
    }

    func toggle() { show(!(offer.isVisible || window.isVisible && state.isOpen)) }

    /// From the menu bar, a shortcut or a spoken request.
    func show(_ isShown: Bool) {
        guard isShown else { return offer.isVisible ? answerLater() : hide() }
        hidden = nil
        if meeting.phase == .offered { offered = nil } else { setOpen(true) }
        update()
    }

    private func answerLater() {
        offer.orderOut(nil)
        offerReach?.reset()
    }

    private func hide() {
        releaseKeyboard()
        hidden = meeting.serial
        vanish()
    }

    private func releaseKeyboard() { window.releaseKeyboard() }

    private func set(textScale: CGFloat) {
        state.textScale = textScale
        places.textScale = textScale
        if !options.isShot { places.save(model.api.folder.meetingPlaces) }
    }

    // MARK: Place

    private var screen: NSScreen? {
        NSScreen.screens.first { $0.localizedName == places.last } ?? NSScreen.screens.first
    }

    /// As it was kept.
    private var spot: MeetingPlace { screen.flatMap { places.screens[$0.localizedName] } ?? MeetingPlace() }

    private func remember(_ change: (inout MeetingPlace) -> Void) {
        guard let screen else { return }
        var next = spot
        change(&next)
        places.screens[screen.localizedName] = next
        places.last = screen.localizedName
        if !options.isShot { places.save(model.api.folder.meetingPlaces) }
    }

    @objc private func place() {
        guard let visible = screen?.visibleFrame else { return }
        let spot = mascot().map { spot.beside($0, visible: visible) } ?? spot
        isPlacing = true
        (state.atRight, state.atBottom) = (spot.atRight, spot.atBottom)
        state.width = spot.widest(visible: visible)
        state.maxHeight = spot.tallest(visible: visible)
        state.textScale = places.textScale ?? 1
        if !window.isVisible { state.isOpen = spot.isOpen }
        window.setFrame(spot.frame(margin: MeetingView.margin, visible: visible), display: true)
        isPlacing = false
        if offer.isVisible { placeOffer() }
        if brief.isVisible { placeBrief() }
    }

    private func placeOffer() { placeByMascot(offer, OfferView.size) }
    private func placeBrief() { placeByMascot(brief, MeetingBriefCard.size) }

    private func placeByMascot(_ window: NSWindow, _ size: CGSize) {
        let mark = mascot()
        let screen = mark.flatMap { mark in NSScreen.screens.first { $0.frame.intersects(mark) } } ?? screen
        guard let visible = screen?.visibleFrame else { return }
        state.isOfferBelow = (mark?.midY ?? visible.maxY) >= visible.midY
        window.setFrame(MeetingPlace.offer(size: size, mascot: mark, visible: visible), display: true)
    }

    func windowDidMove(_ notification: Notification) {
        guard !isPlacing, notification.object as? NSWindow === window else { return }
        settle?.cancel()
        settle = Task { [weak self] in
            repeat { try? await Task.sleep(for: .milliseconds(120)) }
            while !Task.isCancelled && NSEvent.pressedMouseButtons != 0
            if !Task.isCancelled { self?.keepPlace() }
        }
    }

    private func keepPlace() {
        let glass = window.onScreen(glass), middle = CGPoint(x: glass.midX, y: glass.midY)
        guard let screen = NSScreen.screens.first(where: { $0.frame.contains(middle) }) ?? window.screen else { return }
        let next = spot.dropped(glass: glass, visible: screen.visibleFrame)
        places.last = screen.localizedName
        remember { $0 = next }
        place()
    }

    private func drag(width: CGFloat, isOver: Bool) {
        guard let visible = screen?.visibleFrame else { return }
        var next = spot
        next.width = width
        state.width = next.widest(visible: visible)
        if isOver { remember { $0.width = state.width } }
    }

    private func drag(height: CGFloat, isOver: Bool) {
        guard let visible = screen?.visibleFrame else { return }
        var next = spot
        next.height = height
        state.maxHeight = next.tallest(visible: visible)
        if isOver { remember { $0.height = state.maxHeight } }
    }

    // MARK: Screen sharing

    /// Asks macOS to leave these windows out of shared screens, as the user's setting says. Until the setting is
    /// read they are left out.
    private func hide(fromSharing isHidden: Bool) {
        let type: NSWindow.SharingType = options.isShot || options.isCapturable || !isHidden ? .readOnly : .none
        for each in [window, offer, brief] where each.sharingType != type { each.sharingType = type }
    }

    private func followSettings() {
        let revision = withObservationTracking { model.revision(of: ["settings"]) } onChange: { [weak self] in
            Task { @MainActor in self?.followSettings() }
        }
        guard revision > 0 else { return }
        Task {
            guard let prefs: Prefs = try? await model.api.get("prefs") else { return }
            let setting = prefs.groups.flatMap(\.items).first { $0.key == "meetings.hide_when_sharing" }
            hide(fromSharing: setting?.value.bool ?? true)
        }
    }
}
