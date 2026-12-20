import SwiftUI

/// Who said what, as it is said.
struct TranscriptTab: View {
    let meeting: MeetingModel
    let state: MeetingState
    @ViewState private var search = ""

    var body: some View {
        VStack(spacing: 0) {
            TranscriptHead(transcript: meeting.transcript, search: $search).padding(.horizontal, 12).padding(.bottom, 8)
            if meeting.phase == .live, meeting.muted == nil {
                Label("Nova cannot see when you are muted.", systemImage: "microphone.badge.ellipsis")
                    .text(.subheadline).quiet().padding(.bottom, 6)
            }
            if meeting.transcript.isEmpty {
                Text("Nothing said yet.").quiet().frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                TranscriptList(transcript: meeting.transcript, search: search,
                               target: Binding(get: { state.line }, set: { state.line = $0 }),
                               explain: meeting.isOn ? { meeting.help("explain", text: $0); state.open(.help) } : nil,
                               people: (meeting.meeting?.people ?? []).map(\.name),
                               name: { speaker, name in
                                   if let id = meeting.meeting?.id { meeting.name(speaker, name, in: id, meeting.transcript) }
                               })
            }
        }
    }
}

/// Search, and a copy of everything.
struct TranscriptHead: View {
    let transcript: Transcript
    @Binding var search: String
    @ViewState private var isCopied = false

    var body: some View {
        HStack(spacing: 4) {
            SearchField(text: $search)
            SymbolButton(isCopied ? "Copied" : "Copy the transcript", isCopied ? "checkmark" : "doc.on.doc") {
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(transcript.plain, forType: .string)
                isCopied = true
                Task { try? await Task.sleep(for: .seconds(1.5)); isCopied = false }
            }
            .disabled(transcript.rows.isEmpty)
        }
    }
}

private struct SearchField: View {
    @Binding var text: String
    @FocusState private var isFocused: Bool

    var body: some View {
        HStack(spacing: 6) {
            Image(systemName: "magnifyingglass").quiet().accessibilityHidden(true)
            TextField("Search what was said", text: $text, prompt: Text("Search what was said").foregroundStyle(Palette.ink2))
                .textFieldStyle(.plain).focused($isFocused)
            if !text.isEmpty { SymbolButton("Clear", "xmark.circle.fill") { text = "" } }
        }
        .padding(.leading, 10).padding(.trailing, 2).frame(height: 30)
        .fieldFace(isFocused: isFocused, radius: 15, fill: Palette.surface.opacity(0.6))
    }
}

/// The lines of one meeting, live or kept. Thousands of them stay smooth: only those on screen are made.
struct TranscriptList: View {
    let transcript: Transcript
    var search = ""
    /// A call opens at its newest line, a finished meeting at its first.
    var startsAtEnd = true
    @Binding var target: Ref?
    var explain: ((String) -> Void)?
    /// Who was invited, offered when a voice gets its name.
    var people: [String] = []
    var name: ((Speaker, String) -> Void)?
    @ViewState private var position = ScrollPosition(edge: .bottom)
    @ViewState private var isAtEnd = true
    @ViewState private var marked: Ref?
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private var rows: [Transcript.Row] {
        let words = search.trimmingCharacters(in: .whitespaces)
        return words.isEmpty ? transcript.rows : transcript.rows.filter { $0.line.text.localizedStandardContains(words) }
    }

    /// The people invited and the names already given, each once.
    private var names: [String] {
        let given = transcript.speakers.values.filter { !$0.isGuess }.compactMap(\.name)
        return Set(people + given).filter { !$0.isEmpty }.sorted()
    }

    var body: some View {
        let rows = rows, names = names
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 0) {
                ForEach(rows) { row in
                    LineView(row: row, speaker: transcript.speaker(of: row.line), who: transcript.who(row.line), search: search, isMarked: row.id == marked,
                             people: row.startsTurn ? names : [], explain: explain, name: name)
                }
                if search.isEmpty { PartialLines(transcript: transcript) }
            }
            .scrollTargetLayout()
            .padding(.horizontal, 16).padding(.bottom, 12)
        }
        .scrollPosition($position)
        .defaultScrollAnchor(startsAtEnd ? .bottom : .top, for: .initialOffset)
        .defaultScrollAnchor(isAtEnd && search.isEmpty && marked == nil ? .bottom : .top, for: .sizeChanges)
        .softEdges()
        .scrollIndicators(startsAtEnd ? .never : .automatic)
        .onScrollGeometryChange(for: Bool.self) {
            $0.contentOffset.y + $0.containerSize.height >= $0.contentSize.height - 30
        } action: { _, now in isAtEnd = now }
        .overlay { if rows.isEmpty, !search.isEmpty { Text("No line has these words.").quiet() } }
        .overlay(alignment: .bottom) {
            if startsAtEnd, !isAtEnd, search.isEmpty {
                Button { marked = nil; withAnimation(reduceMotion ? nil : .smooth(duration: 0.3)) { position.scrollTo(edge: .bottom) } } label: {
                    Label("Latest", systemImage: "arrow.down")
                }
                .buttonStyle(AccentPill()).text(.callout).padding(.bottom, 10)
            }
        }
        .onChange(of: target, initial: true) { _, line in
            guard let line else { return }
            marked = line
            target = nil
            Task { position.scrollTo(id: line, anchor: .center) }        // after the list is laid out
        }
    }
}

private struct LineView: View, Equatable {
    let row: Transcript.Row
    let speaker: Speaker?
    let who: String
    let search: String
    let isMarked: Bool
    let people: [String]
    let explain: ((String) -> Void)?
    let name: ((Speaker, String) -> Void)?

    nonisolated static func == (a: LineView, b: LineView) -> Bool {
        a.row == b.row && a.speaker == b.speaker && a.who == b.who && a.search == b.search && a.isMarked == b.isMarked && a.people == b.people
    }

    var body: some View {
        switch row.line.channel {
        case "gap": gap
        case "screen": screen
        default: words
        }
    }

    /// What somebody showed. Set apart, because nobody said it.
    private var screen: some View {
        VStack(alignment: .leading, spacing: 3) {
            HStack(spacing: 6) {
                Label("On screen", systemImage: "rectangle.inset.filled.on.rectangle").text(.callout, .semibold)
                Text(time).text(.subheadline).quiet().monospacedDigit()
            }
            said
        }
        .padding(.horizontal, 10).padding(.vertical, 8)
        .background(isMarked ? Palette.star.opacity(0.28) : Palette.hover, in: .rect(cornerRadius: 10))
        .padding(.top, 10).padding(.bottom, 2)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("On screen, \(time): \(row.line.text)")
    }

    private var said: some View {
        Text(search.isEmpty ? AttributedString(row.line.text) : Prose.snippet(row.line.text, query: search))
            .lineSpacing(1.5).textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
            .directed(by: row.line.text)
    }

    private var time: String { Say.clock(seconds: row.line.t0) }
    private var isMine: Bool { row.line.channel == "me" }

    private var words: some View {
        VStack(alignment: .leading, spacing: 2) {
            if row.startsTurn {
                HStack(spacing: 6) {
                    if let speaker, !isMine, let name {
                        SpeakerName(speaker: speaker, people: people) { name(speaker, $0) }
                    } else {
                        Text(who).text(.callout, .semibold)
                            .foregroundStyle(isMine ? Palette.accentInk : Palette.ink)
                    }
                    Text(time).text(.subheadline).quiet().monospacedDigit()
                }
                .padding(.top, 10).frame(maxWidth: .infinity, alignment: .leading)
                .directed(by: row.line.text)
            }
            said
        }
        .padding(.vertical, 2).padding(.horizontal, 6)
        .background(isMarked ? Palette.star.opacity(0.28) : .clear, in: .rect(cornerRadius: 8))
        .padding(.horizontal, -6)
        .contextMenu {
            if let explain { Button("Explain this") { explain(row.line.text) } }
            Button("Copy") {
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(row.line.text, forType: .string)
            }
        }
        .accessibilityElement(children: row.startsTurn && speaker != nil ? .contain : .ignore)
        .accessibilityLabel("\(who), \(time): \(row.line.text)")
    }

    private var gap: some View {
        HStack(spacing: 8) {
            Hairline()
            Text(row.line.text.isEmpty ? "Not heard" : row.line.text).text(.subheadline).quiet()
                .fixedSize()
            Hairline()
        }
        .padding(.vertical, 8)
        .accessibilityElement(children: .combine)
    }
}

/// Whose voice this is. A guess looks like one; the menu confirms or corrects it, for the whole meeting.
private struct SpeakerName: View {
    let speaker: Speaker
    let people: [String]
    let give: (String) -> Void
    @ViewState private var isWriting = false
    @ViewState private var text = ""
    @FocusState private var isFocused: Bool

    var body: some View {
        if isWriting {
            TextField("Name", text: $text)
                .textFieldStyle(.plain).text(.callout, .semibold).focused($isFocused)
                .padding(.horizontal, 8).padding(.vertical, 2).frame(width: 150)
                .background(Palette.hover, in: .capsule)
                .onSubmit { save(text) }
                .onExitCommand { isWriting = false }
                .onAppear { isFocused = true }
        } else {
            Menu {
                if speaker.isGuess {
                    Button("Yes, this is \(speaker.label)", systemImage: "checkmark") { save(speaker.label) }
                    if let proof = speaker.proof { Text(proof) }
                    Divider()
                }
                ForEach(people.filter { $0 != speaker.name }, id: \.self) { name in Button(name) { save(name) } }
                Divider()
                Button("Another name\u{2026}") { text = ""; isWriting = true }
            } label: {
                HStack(spacing: 3) {
                    Text(speaker.label).text(.callout, .semibold)
                    if speaker.isGuess { Text("?").text(.callout, .semibold).foregroundStyle(Palette.accentInk) }
                }
                .opacity(speaker.isGuess ? 0.75 : 1)
                .contentShape(.rect)
            }
            .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden).fixedSize()
            .help(speaker.isGuess ? "Nova thinks this is \(speaker.label). Click to confirm or correct it." : "Change the name")
            .accessibilityLabel(speaker.isGuess ? "Perhaps \(speaker.label)" : speaker.label)
            .accessibilityHint("Names this voice in the whole meeting")
        }
    }

    private func save(_ name: String) {
        let clean = name.trimmingCharacters(in: .whitespacesAndNewlines)
        isWriting = false
        if !clean.isEmpty { give(clean) }
    }
}

/// The words being spoken now, lighter until they are final.
private struct PartialLines: View {
    let transcript: Transcript

    var body: some View {
        ForEach(transcript.partial.sorted { $0.key > $1.key }, id: \.key) { _, text in
            Text(text).lineSpacing(1.5).quiet()
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                .directed(by: text)
                .padding(.vertical, 4)
                .accessibilityHidden(true)
        }
    }
}
