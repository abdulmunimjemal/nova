import SwiftUI

/// The open panel: what to press, the answers, the transcript and the user's notes.
struct MeetingPanel: View {
    let meeting: MeetingModel
    let state: MeetingState
    let actions: MeetingWindowActions

    var body: some View {
        UpTo(height: state.maxHeight) {
            VStack(spacing: 0) {
                header
                Tabs(selection: Binding(get: { state.tab }, set: { state.tab = $0 }))
                    .padding(.horizontal, 12).padding(.bottom, 10)
                if let notice { noticeRow(notice).padding(.horizontal, 12).padding(.bottom, 10) }
                switch state.tab {
                case .help: HelpTab(meeting: meeting, state: state, actions: actions)
                case .transcript: TranscriptTab(meeting: meeting, state: state).frame(height: tall)
                case .notes: NotesTab(meeting: meeting).frame(height: tall)
                }
            }
        }
        .frame(width: state.width)
        .clipShape(.rect(cornerRadius: 24, style: .continuous))
    }

    /// The transcript and the notes are long by nature, so they get a steady height.
    private var tall: CGFloat { min(460, state.maxHeight - 96 - (notice == nil ? 0 : 60)) }

    private var header: some View {
        HStack(spacing: 8) {
            VStack(alignment: .leading, spacing: 0) {
                Text(meeting.meeting?.name ?? "Meeting").roundText(.title3).lineLimit(1)
                    .directed(by: meeting.meeting?.name ?? "")
            }
            .accessibilityAddTraits(.isHeader)
            Spacer(minLength: 8)
            PillStatus(meeting: meeting).text(.callout)
            HStack(spacing: 0) {
                if meeting.phase == .paused {
                    SymbolButton("Resume", "play.fill") { meeting.command(.resume) }
                } else if meeting.phase == .live {
                    SymbolButton("Pause", "pause.fill") { meeting.command(.pause) }
                }
                SymbolButton("Make it small", state.atBottom ? "chevron.down" : "chevron.up") { actions.setOpen(false) }
            }
        }
        .padding(.leading, 16).padding(.trailing, 10)
        .frame(height: 46)
        .contentShape(.rect)
        .gesture(WindowDragGesture())
        .contextMenu { MeetingMenu(meeting: meeting, state: state, actions: actions) }
    }

    // MARK: One line about what is not as usual

    private struct Notice { var text: String; var button: String?; var action: () -> Void = {} }

    private var notice: Notice? {
        if let trouble = meeting.trouble { return Notice(text: trouble) }
        switch meeting.phase {
        case .ending:
            return Notice(text: "Coming back to the call continues here.", button: "Write notes now") { meeting.command(.end) }
        case .paused:
            return Notice(text: "Nothing is heard while paused.", button: "Resume") { meeting.command(.resume) }
        case .done where meeting.notes == .ready:
            return Notice(text: "Your notes are ready.", button: "Open") {
                if let id = meeting.meeting?.id { actions.openNotes(id) }
            }
        case .live:
            if let problem = meeting.problem { return Notice(text: problem) }
            if let end = meeting.now.endsAt {
                return Notice(text: "Nobody is talking. This meeting ends at \(Say.time(end)).", button: "Keep going") {
                    meeting.command(.keepGoing)
                }
            }
            if meeting.isNotesOnly {
                return Notice(text: "Notes only. Help is off.", button: "Turn help on") {
                    meeting.command(.start)
                }
            }
            return nil
        default: return nil
        }
    }

    private func noticeRow(_ notice: Notice) -> some View {
        HStack(spacing: 8) {
            Text(notice.text).text(.callout).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 4)
            if let button = notice.button {
                Button(button, action: notice.action).buttonStyle(QuietPill()).text(.callout).fixedSize()
            }
        }
        .padding(.leading, 12).padding(.trailing, 6).padding(.vertical, 6)
        .background(Palette.accentSoft, in: .rect(cornerRadius: 14, style: .continuous))
    }
}

/// Help, Transcript, My Notes. Drawn here because the system's segmented control greys out in a window that is
/// never active.
private struct Tabs: View {
    @Binding var selection: MeetingState.Tab
    @Namespace private var space
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        HStack(spacing: 2) {
            ForEach(MeetingState.Tab.allCases, id: \.self) { tab in
                Button { selection = tab } label: {
                    Text(tab.rawValue).text(.callout, tab == selection ? .semibold : .regular).lineLimit(1)
                        .foregroundStyle(tab == selection ? Palette.ink : Palette.ink2)
                        .frame(maxWidth: .infinity).padding(.vertical, 5)
                        .background {
                            if tab == selection {
                                Capsule().fill(Palette.accentSoft2).matchedGeometryEffect(id: "tab", in: space)
                            }
                        }
                        .contentShape(.capsule)
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(tab == selection ? .isSelected : [])
            }
        }
        .padding(2)
        .background(Palette.hover, in: .capsule)
        .animation(reduceMotion ? nil : .spring(duration: 0.28, bounce: 0.12), value: selection)
    }
}

// MARK: - Help

private struct HelpTab: View {
    let meeting: MeetingModel
    let state: MeetingState
    let actions: MeetingWindowActions

    var body: some View {
        VStack(spacing: 0) {
            if canHelp { buttons.padding(.horizontal, 12).padding(.bottom, 10) }
            if meeting.cards.isEmpty {
                Text(empty).quiet()
                    .multilineTextAlignment(.center).fixedSize(horizontal: false, vertical: true)
                    .padding(.horizontal, 24).padding(.top, 14).padding(.bottom, 22)
            } else {
                CardList(meeting: meeting, state: state, actions: actions).padding(.bottom, canAsk ? 0 : 12)
            }
            if canAsk { AskRow(meeting: meeting, state: state, done: actions.releaseKeyboard).padding(12) }
        }
    }

    private var canAsk: Bool { meeting.isOn && !meeting.isNotesOnly }

    /// Words to say are of use while somebody listens to them.
    private var canHelp: Bool { (meeting.phase == .live || meeting.phase == .paused) && !meeting.isNotesOnly }

    private var empty: String {
        if meeting.isNotesOnly { return "Nova writes down what is said. The notes come after the call." }
        return switch meeting.phase {
        case .live: "Listening. Press What do I say when you need words."
        case .paused, .ending: "You can still ask about what was said."
        default: "No help was asked for in this call."
        }
    }

    private var buttons: some View {
        HStack(spacing: 8) {
            Button { meeting.help("say") } label: {
                // The label keeps its size while the press is on its way.
                Text("What do I say").opacity(meeting.asking.contains("say") ? 0.6 : 1)
            }
            .buttonStyle(AccentPill(isWide: true))
            .help("Words you can say now")
            Button { meeting.help("catch_up") } label: {
                Text("Catch me up").opacity(meeting.asking.contains("catch_up") ? 0.6 : 1)
            }
            .buttonStyle(QuietPill(isWide: true))
            .help("What you missed")
            Menu {
                Button("Recap so far", systemImage: "list.bullet") { meeting.help("recap") }
                Button("Questions to ask", systemImage: "questionmark.bubble") { meeting.help("questions") }
                Button("Explain the last term", systemImage: "character.book.closed") { meeting.help("explain") }
                Divider()
                Button("Look at my screen", systemImage: "macwindow") { meeting.help("screen", seesScreen: true) }
            } label: {
                Image(systemName: "ellipsis").text(.body, .semibold).padding(.horizontal, 8).frame(maxHeight: .infinity)
                    .background(Palette.surface.opacity(0.6), in: .capsule)
                    .overlay { Capsule().strokeBorder(Palette.line, lineWidth: 0.5) }.contentShape(.capsule)
            }
            .fixedSize(horizontal: true, vertical: false)
            .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden)
            .help("More help")
            .accessibilityLabel("More help")
        }
        .fixedSize(horizontal: false, vertical: true)
        .text(.body)
    }
}

/// The answers, newest at the end. Follows the newest only while nobody reads something else.
private struct CardList: View {
    let meeting: MeetingModel
    let state: MeetingState
    let actions: MeetingWindowActions
    @ViewState private var position = ScrollPosition(edge: .bottom)
    @ViewState private var view = Seen()
    @ViewState private var newestTop: CGFloat?
    @ViewState private var isFollowing = true
    @ViewState private var waiting: Ref?
    @ViewState private var showsAll = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    struct Seen: Equatable { var offset: CGFloat = 0; var content: CGFloat = 0; var viewport: CGFloat = 0 }

    /// Enough for a glance back; the rest is one click away, and a long call stays light.
    private var shown: ArraySlice<LiveCard> { showsAll ? meeting.cards[...] : meeting.cards.suffix(20) }

    var body: some View {
        ScrollView {
            VStack(spacing: 6) {
                if shown.count < meeting.cards.count {
                    Button("Show earlier") { showsAll = true }.buttonStyle(QuietPill()).text(.callout)
                }
                ForEach(shown) { card in
                    let isNewest = card.id == meeting.newest?.id
                    CardView(card: card, meeting: meeting, state: state, actions: actions, isNewest: isNewest)
                        .onGeometryChange(for: CGFloat?.self) { isNewest ? $0.frame(in: .named("cards")).minY : nil }
                            action: { if let top = $0 { newestTop = top } }
                        .transition(.opacity)
                }
            }
            .padding(.horizontal, 8).padding(.top, 2)
            .coordinateSpace(.named("cards"))
        }
        .scrollPosition($position)
        .softEdges()
        .scrollIndicators(.never)
        .onScrollGeometryChange(for: Seen.self) {
            Seen(offset: $0.contentOffset.y, content: $0.contentSize.height, viewport: $0.containerSize.height)
        } action: { old, new in
            view = new
            if old.content != new.content || old.viewport != new.viewport { follow() }
        }
        .onChange(of: newestTop) { follow() }
        .onScrollPhaseChange { _, phase in
            // Only the user's own scrolling decides whether the list keeps following.
            if phase == .interacting { isFollowing = false }
            if phase == .idle, isAtEnd { isFollowing = true; waiting = nil }
        }
        .onChange(of: meeting.newest?.id) { old, new in if let new { arrived(new, after: old) } }
        .overlay(alignment: .bottom) {
            if waiting != nil {
                Button { isFollowing = true; waiting = nil; follow(isAnimated: true) } label: {
                    Label("1 new", systemImage: "arrow.down")
                }
                .buttonStyle(AccentPill()).text(.callout).padding(.bottom, 8)
                .transition(reduceMotion ? .opacity : .move(edge: .bottom).combined(with: .opacity))
            }
        }
        .animation(.smooth(duration: 0.2), value: waiting)
    }

    private var isAtEnd: Bool { view.offset >= Follow.offset(content: view.content, viewport: view.viewport, newestTop: newestTop) - 12 }

    private func follow(isAnimated: Bool = false) {
        guard isFollowing else { return }
        let target = Follow.offset(content: view.content, viewport: view.viewport, newestTop: newestTop)
        guard abs(target - view.offset) > 0.5 else { return }
        if isAnimated, !reduceMotion { withAnimation(.smooth(duration: 0.3)) { position.scrollTo(y: target) } }
        else { position.scrollTo(y: target) }
    }

    private func arrived(_ id: Ref, after old: Ref?) {
        guard let card = meeting.cards.last(where: { $0.id == id }) else { return }
        let before = meeting.cards.last { $0.id == old }
        let last = before.flatMap { card in card.finished.map { (words: card.text.wordCount, age: Date.now.timeIntervalSince($0)) } }
        if Follow.takes(isAsked: card.isAsked, isAtEnd: isFollowing, isHovered: state.isHovered, lastAnswer: last) {
            (isFollowing, waiting) = (true, nil)
        } else {
            isFollowing = false
            // When everything fits there is nothing to scroll to, and nothing has moved.
            waiting = view.content + 60 > view.viewport ? id : nil
        }
    }
}

/// A typed question: about the call, anything else, or the card it continues.
private struct AskRow: View {
    let meeting: MeetingModel
    let state: MeetingState
    /// Sent: the keyboard goes back to the call.
    let done: () -> Void
    @ViewState private var text = ""
    @FocusState private var isFocused: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            if let card = state.continues { about(card) }
            field
        }
    }

    private func about(_ card: LiveCard) -> some View {
        HStack(spacing: 5) {
            Image(systemName: "arrow.turn.down.right").accessibilityHidden(true)
            Text("About: \(CardView.question(of: card.card))").lineLimit(1)
            SymbolButton("Ask something new", "xmark") { state.continues = nil }
        }
        .text(.callout).quiet().padding(.leading, 10)
    }

    private var field: some View {
        HStack(spacing: 8) {
            let prompt = state.continues == nil ? "Ask about this call" : "Ask more about this"
            TextField(prompt, text: $text, prompt: Text(prompt).foregroundStyle(Palette.ink2), axis: .vertical)
                .textFieldStyle(.plain).lineLimit(1...4).focused($isFocused)
                .onSubmit(send)
                .directed(by: text)
            if !text.isEmpty {
                Button(action: send) {
                    Image(systemName: "arrow.up").font(.system(size: 12, weight: .bold)).foregroundStyle(Palette.onAccent)
                        .frame(width: 24, height: 24).background(Palette.accent, in: .circle).contentShape(.circle)
                }
                .buttonStyle(.plain).help("Ask").accessibilityLabel("Ask")
            }
        }
        .padding(.leading, 12).padding(.trailing, 6).padding(.vertical, 5)
        .frame(minHeight: 34)
        .fieldFace(isFocused: isFocused, radius: 17, fill: Palette.surface.opacity(0.6))
    }

    private func send() {
        let question = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !question.isEmpty else { return }
        if let card = state.continues { meeting.help("follow", text: question, about: card) }
        else { meeting.help("ask", text: question) }
        (text, state.continues) = ("", nil)
        done()
    }
}
