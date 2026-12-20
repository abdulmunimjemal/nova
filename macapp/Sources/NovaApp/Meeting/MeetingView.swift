import SwiftUI

/// The window during a call: one piece of glass that is a small pill, the pill with a new answer on it, or the
/// whole panel. Around it the window is empty and lets clicks through.
struct MeetingView: View {
    let meeting: MeetingModel
    let state: MeetingState
    var actions = MeetingWindowActions()
    /// The glass's own frame in the window.
    var onFrame: (CGRect) -> Void = { _ in }

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    static let margin: CGFloat = 20

    var body: some View {
        Group {
            if state.isOpen {
                MeetingPanel(meeting: meeting, state: state, actions: actions)
            } else {
                MeetingPill(meeting: meeting, state: state, actions: actions)
            }
        }
        .meetingGlass(corner: state.isOpen || state.peek != nil ? 24 : 20)
        .overlay { if state.isOpen { ResizeEdges(state: state, actions: actions) } }
        .onGeometryChange(for: CGRect.self) { $0.frame(in: .global) } action: { onFrame($0) }
        .padding(Self.margin)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: alignment)
        .animation(reduceMotion ? .easeInOut(duration: 0.15) : .spring(duration: 0.38, bounce: 0.12), value: shapeKey)
        .foregroundStyle(Palette.ink).tint(Palette.accent)
        .text(.body)                                     // for everything that does not say its own size
        .environment(\.textScale, state.textScale)
        .environment(\.appearsActive, true)              // the window is never the active one
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Nova in this call")
    }

    private var alignment: Alignment {
        Alignment(horizontal: state.atRight ? .trailing : .leading, vertical: state.atBottom ? .bottom : .top)
    }

    /// What changes the shape. Words arriving are not in it: they grow the glass line by line, without a spring.
    private var shapeKey: [String] {
        ["\(state.isOpen)", state.tab.rawValue, state.peek?.id.description ?? "", "\(meeting.phase)"]
    }
}

/// Grab the side or the bottom to make the panel wider or taller.
private struct ResizeEdges: View {
    let state: MeetingState
    let actions: MeetingWindowActions
    @ViewState private var start: CGSize?

    var body: some View {
        GeometryReader { space in
            let size = space.size
            edge(state.atRight ? .leading : .trailing, size)
                .frame(width: 8, height: max(0, size.height - 44))
                .position(x: state.atRight ? 1 : size.width - 1, y: size.height / 2)
            edge(state.atBottom ? .top : .bottom, size)
                .frame(width: max(0, size.width - 44), height: 8)
                .position(x: size.width / 2, y: state.atBottom ? 1 : size.height - 1)
        }
        .environment(\.layoutDirection, .leftToRight)
        .accessibilityHidden(true)
    }

    private func edge(_ side: FrameResizePosition, _ size: CGSize) -> some View {
        Color.clear.contentShape(.rect)
            .pointerStyle(.frameResize(position: side))
            .gesture(DragGesture(minimumDistance: 1, coordinateSpace: .global)
                .onChanged { drag($0, side, size, isOver: false) }
                .onEnded { drag($0, side, size, isOver: true); start = nil })
    }

    private func drag(_ value: DragGesture.Value, _ side: FrameResizePosition, _ size: CGSize, isOver: Bool) {
        let from = start ?? size
        start = from
        switch side {
        case .leading: actions.dragWidth(from.width - value.translation.width, isOver)
        case .trailing: actions.dragWidth(from.width + value.translation.width, isOver)
        case .top: actions.dragHeight(from.height - value.translation.height, isOver)
        default: actions.dragHeight(from.height + value.translation.height, isOver)
        }
    }
}

// MARK: - The pill

struct MeetingPill: View {
    let meeting: MeetingModel
    let state: MeetingState
    let actions: MeetingWindowActions

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 9) {
                NovaFace(size: 24)
                PillStatus(meeting: meeting)
                if !state.unseen.isEmpty, state.peek == nil {
                    Text(state.unseen.count, format: .number)
                        .text(.subheadline, .bold).monospacedDigit().foregroundStyle(Palette.onAccent)
                        .padding(.horizontal, 6).padding(.vertical, 1).background(Palette.accent, in: .capsule)
                        .accessibilityLabel("\(state.unseen.count) new")
                }
                if state.peek != nil { Spacer(minLength: 0) }
            }
            .padding(.leading, 8).padding(.trailing, 14)
            .frame(height: 40)
            if let card = state.peek { PeekView(card: card).padding([.horizontal, .bottom], 14) }
        }
        .frame(width: state.peek == nil ? nil : min(state.width, 400))
        .contentShape(.rect(cornerRadius: 20))
        .gesture(WindowDragGesture())
        .simultaneousGesture(TapGesture().onEnded(open))
        .contextMenu { MeetingMenu(meeting: meeting, state: state, actions: actions) }
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
        .accessibilityHint("Opens the panel")
        .accessibilityAction { open() }
    }

    private func open() {
        if meeting.phase == .done, let id = meeting.meeting?.id { actions.openNotes(id) } else { actions.setOpen(true) }
    }
}

/// What the meeting is doing, in as few marks as possible.
struct PillStatus: View {
    let meeting: MeetingModel

    var body: some View {
        HStack(spacing: 8) {
            switch meeting.phase {
            case .paused:
                mark("pause.fill", Palette.ink2)
                Text("Paused")
            case .ending:
                mark("phone.down.fill", Palette.ink2)
                Text("Call ended")
            case .writing, .done:
                afterwards
            default:
                if let problem = meeting.problem {
                    mark("exclamationmark.triangle.fill", Palette.danger)
                    Text(problem).lineLimit(1).frame(maxWidth: 240)
                } else {
                    if meeting.isThinking { ThinkingDots() } else { ChannelDots(meeting: meeting) }
                    if meeting.muted == true { mark("microphone.slash.fill", Palette.ink2).help("You are muted. Your words are not kept.") }
                    if meeting.now.readingScreen == true {
                        mark("rectangle.inset.filled.on.rectangle", Palette.ink2).help("Reading the screen that is shared in the call")
                    }
                    if let end = meeting.now.endsAt {
                        Text("Ends at \(Say.time(end))").foregroundStyle(Palette.starInk).help("Nobody is talking")
                    } else {
                        MeetingTimer(started: meeting.meeting?.started)
                    }
                }
            }
        }
        .text(.body, .medium)
        .fixedSize()
        .contentTransition(.opacity)
        .accessibilityElement(children: .combine)
        .accessibilityLabel(spoken)
    }

    @ViewBuilder private var afterwards: some View {
        switch meeting.notes {
        case .ready:
            mark("checkmark.circle.fill", Palette.ok)
            Text("Your notes are ready")
        case .failed:
            mark("exclamationmark.triangle.fill", Palette.danger)
            Text("The notes could not be written")
        case .writing:
            ThinkingDots()
            Text("Writing your notes")
        case nil:
            mark("phone.down.fill", Palette.ink2)
            Text("Call ended")
        }
    }

    private func mark(_ symbol: String, _ colour: Color) -> some View {
        Image(systemName: symbol).font(.system(size: 12, weight: .semibold)).foregroundStyle(colour)
    }

    private var spoken: String {
        switch meeting.phase {
        case .paused: "Paused"
        case .ending: "The call has ended"
        case .writing: "Writing your notes"
        case .done: meeting.notes == .ready ? "Your notes are ready" : "The call has ended"
        default: meeting.problem ?? ["Listening", meeting.muted == true ? "you are muted" : nil,
                                     meeting.now.readingScreen == true ? "reading the shared screen" : nil]
            .compactMap(\.self).joined(separator: ", ")
        }
    }
}

/// A new answer on the pill: what was asked and the one sentence to say.
private struct PeekView: View {
    let card: LiveCard

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            let question = CardView.question(of: card.card)
            Text(question).text(.callout).quiet().lineLimit(2)
                .frame(maxWidth: .infinity, alignment: .leading)
                .directed(by: question)
            if card.isEmpty {
                ThinkingDots().frame(height: 24)
            } else {
                Text(Prose.inline(card.text.lead.isEmpty ? (card.card.text ?? "") : card.text.lead))
                    .text(.title3, .semibold).lineSpacing(1.5).lineLimit(5)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .environment(\.layoutDirection, card.text.isRightToLeft ? .rightToLeft : .leftToRight)
            }
        }
        .transition(.opacity)
    }
}

/// The same choices on the pill and in the panel.
struct MeetingMenu: View {
    let meeting: MeetingModel
    let state: MeetingState
    let actions: MeetingWindowActions

    static func copy(_ text: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
    }

    var body: some View {
        if meeting.phase == .paused {
            Button("Resume", systemImage: "play.fill") { meeting.command(.resume) }
        } else if meeting.phase == .live {
            Button("Pause", systemImage: "pause.fill") { meeting.command(.pause) }
        }
        if meeting.isOn {
            if meeting.isNotesOnly {
                Button("Turn help on", systemImage: "sparkle") { meeting.command(.start) }
            } else {
                Button("Notes only", systemImage: "note.text") { meeting.command(.notesOnly) }
            }
            Button("End and write notes", systemImage: "stop.fill") { meeting.command(.end) }
            Divider()
        }
        if let sentence = meeting.now.consentText, !sentence.isEmpty {
            Button("Copy a sentence for the call's chat", systemImage: "text.bubble") { Self.copy(sentence) }
        }
        Picker("Text size", systemImage: "textformat.size", selection: Binding(get: { state.textScale }, set: { actions.setTextScale($0) })) {
            Text("Regular").tag(CGFloat(1))
            Text("Large").tag(CGFloat(1.2))
            Text("Larger").tag(CGFloat(1.45))
        }
        .pickerStyle(.menu)
        Button("Hide", systemImage: "eye.slash", action: actions.hide)
    }
}
