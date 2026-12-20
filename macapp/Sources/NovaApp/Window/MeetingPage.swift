import AppKit
import SwiftUI

/// One meeting: the notes, what to do, and the transcript beside them that every point can open.
struct MeetingPage: View {
    let model: AppModel
    let spot: MeetingSpot
    let showPanel: () -> Void
    let leave: () -> Void
    @Environment(Router.self) private var router
    @ViewState private var transcript = Transcript()
    @ViewState private var showsTranscript = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @ViewState private var line: Ref?
    @ViewState private var people: [String] = []

    var body: some View {
        HStack(alignment: .top, spacing: 0) {
            if isWide || !showsTranscript {
                Loading(model: model, areas: ["meetings"]) { [id = spot.id] api in
                    try await api.get("meetings/\(id)") as MeetingReply
                } content: { reply in
                    NotesPage(model: model, router: router, reply: reply, transcript: transcript, showsTranscript: $showsTranscript,
                              showPanel: showPanel, leave: leave, show: show)
                        .onChange(of: reply.speakers, initial: true) { transcript.take(reply.speakers ?? []) }
                        .onChange(of: reply.meeting.people, initial: true) { people = (reply.meeting.people ?? []).map(\.name) }
                }
            }
            if showsTranscript {
                Beside(transcript: transcript, line: $line, people: people, close: { showsTranscript = false }) { speaker, name in
                    model.meeting.name(speaker, name, in: Ref(id: spot.id), transcript)
                }
                .frame(width: isWide ? min(400, router.pageWidth * 0.4) : nil)
                .transition(reduceMotion ? .opacity : .move(edge: .trailing).combined(with: .opacity))
            }
        }
        .animation(reduceMotion ? nil : .smooth(duration: 0.25), value: showsTranscript)
        .onAppear { router.inside = "Meeting" }
        .onDisappear { router.inside = "" }
        .task(id: model.revision(of: ["meetings"])) {
            await model.meeting.readLines(of: Ref(id: spot.id), into: transcript)
        }
        .onAppear { if let line = spot.line { show(line) } }
    }

    /// Room for the notes and the transcript side by side.
    private var isWide: Bool { router.pageWidth >= 780 }

    private func show(_ id: Ref) {
        showsTranscript = true
        line = id
    }
}

/// The transcript on a surface of its own beside the notes, with its own search.
private struct Beside: View {
    let transcript: Transcript
    @Binding var line: Ref?
    let people: [String]
    let close: () -> Void
    let name: (Speaker, String) -> Void
    @ViewState private var search = ""

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Text("Transcript").font(.round(15)).accessibilityAddTraits(.isHeader)
                Spacer()
                IconButton("Close the transcript", .close, action: close)
            }
            .padding(EdgeInsets(top: 12, leading: 18, bottom: 4, trailing: 12))
            TranscriptHead(transcript: transcript, search: $search).padding(EdgeInsets(top: 4, leading: 14, bottom: 10, trailing: 12))
            if transcript.isEmpty {
                Text("The transcript is not kept.").foregroundStyle(Palette.ink3).frame(maxHeight: .infinity)
            } else {
                TranscriptList(transcript: transcript, search: search, startsAtEnd: false, target: $line,
                               people: people, name: name)
            }
        }
        .frame(maxWidth: .infinity)
        .card(radius: 16)
        .padding(EdgeInsets(top: 8, leading: 0, bottom: 16, trailing: 16))
    }
}

private struct NotesPage: View {
    let model: AppModel
    let router: Router
    let reply: MeetingReply
    let transcript: Transcript
    @Binding var showsTranscript: Bool
    let showPanel: () -> Void
    let leave: () -> Void
    let show: (Ref) -> Void
    @ViewState private var draft: NotesBody?
    @ViewState private var name = ""
    @ViewState private var isRewriting = false
    @ViewState private var isDeleting = false
    @ViewState private var showsAnswers = false
    @ViewState private var showsBrief = false
    @ViewState private var question = AskedQuestion()

    private var meeting: Meeting { reply.meeting }
    private var body_: NotesBody? { draft ?? reply.notes?.body.map(NotesBody.init) }
    private var hasTranscript: Bool { !transcript.isEmpty }
    private var isOn: Bool { ["live", "paused", "ending"].contains(meeting.state ?? "") }
    private var path: String { "meetings/\(meeting.id)" }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 26) {
                header
                if isOn {
                    StateRow(symbol: "waveform", text: "This call is going on now.", button: "Show panel", action: showPanel)
                }
                if let brief = reply.brief, body_ == nil {
                    VStack(alignment: .leading, spacing: 9) {
                        NotesHead("Brief before the meeting")
                        BriefText(brief: brief, actions: briefActions).padding(18).card()
                    }
                }
                if let body_ { notes(body_) } else if !isOn { noNotes }
                if body_?.mine.isEmpty ?? true { marks(reply.marks ?? []) }
                if draft == nil { briefBefore }
                if !isOn, draft == nil { answers }
                cost
            }
            .padding(EdgeInsets(top: 8, leading: gap, bottom: 32, trailing: gap))
            .frame(maxWidth: Page.meetings.column, alignment: .leading).frame(maxWidth: .infinity)
        }
        .safeAreaBar(edge: .bottom) { askBar }
        .atToolbarEnd(isAtEdge: showsTranscript) { tools }
        .confirmationDialog("Delete this meeting?", isPresented: $isDeleting) {
            Button("Delete meeting", role: .destructive) {
                Task { if await model.change("DELETE", path, done: "Deleted")?.ok != false { leave() } }
            }
        } message: { Text("Its notes, transcript and answers are removed for good. Tasks you added stay.") }
    }

    // MARK: Head

    private var header: some View {
        VStack(alignment: .leading, spacing: 5) {
            Button("Meetings", systemImage: Icon.back.rawValue, action: leave).buttonStyle(LinkButton(size: 13))
                .keyboardShortcut("[").padding(.bottom, 6)
            TextField("Title", text: $name, axis: .vertical)
                .textFieldStyle(.plain).font(.round(26, .bold)).kerning(-0.2).labelsHidden()
                .directed(by: name)
                .onAppear { name = meeting.name }
                .onChange(of: meeting.name) { name = meeting.name }
                .onSubmit(rename)
                .accessibilityLabel("Title")
            Text(about).foregroundStyle(Palette.ink2)
        }
    }

    private var about: String {
        let people = (meeting.people ?? []).map(\.name).filter { !$0.isEmpty }.joined(separator: ", ")
        return [meeting.started.map(Say.moment), meeting.length.map(Say.length), people.isEmpty ? nil : people,
                (meeting.app ?? "").isEmpty ? nil : "on \(meeting.app!)"].compactMap { $0 }.joined(separator: " \u{00B7} ")
    }

    private func rename() {
        let clean = name.trimmingCharacters(in: .whitespacesAndNewlines)
        if clean.isEmpty { name = meeting.name }
        else if clean != meeting.name { Task { await model.change("PATCH", path, ["title": .string(clean)]) } }
    }

    // MARK: Notes

    @ViewBuilder private var noNotes: some View {
        switch meeting.notesState {
        case "writing", "":
            HStack(spacing: 10) {
                ThinkingDots()
                Text("Writing your notes. The transcript is ready to read.").foregroundStyle(Palette.ink2)
            }
            .accessibilityElement(children: .combine)
            .onAppear { showsTranscript = true }
        case "waiting":
            StateRow(symbol: "clock", text: meeting.notesReason ?? "The notes are waiting for the model. Nova tries again by itself.",
                     button: "Try now") { rewrite("") }
        case "failed":
            StateRow(symbol: "exclamationmark.triangle.fill", text: meeting.notesReason ?? "The notes could not be written.",
                     button: "Try again") { rewrite("") }
        default:
            StateRow(symbol: "text.badge.xmark", text: meeting.notesReason ?? "There are no notes for this meeting.")
        }
    }

    @ViewBuilder private func notes(_ notes: NotesBody) -> some View {
        if meeting.notesState == "writing" {
            HStack(spacing: 10) {
                ThinkingDots()
                Text("Writing them again").foregroundStyle(Palette.ink2)
            }
        }
        let summary = notes.summary.isEmpty ? notes.summaryLine : notes.summary
        if draft != nil {
            EditText(text: summary, font: .body(15)) { edit($0, [.key("summary")]) }
        } else if !summary.isEmpty {
            AnswerText(text: .whole(summary), lead: .title3, rest: .title3)
        }
        points("Decisions", notes.decisions, symbol: "checkmark.seal")
        let actions = reply.actions ?? []
        if !actions.isEmpty { ActionList(actions: actions, show: hasTranscript ? show : nil, answer: answer) }
        ForEach(notes.topics) { topic in points(topic.title, topic.points, title: topic.path) }
        points("Open questions", notes.questions, symbol: "questionmark.circle")
        points("Still open from before", notes.stillOpen, symbol: "arrow.uturn.backward.circle")
        marks(notes.mine)
    }

    @ViewBuilder private func points(_ name: String, _ points: [NotesBody.Point], symbol: String? = nil,
                                     title: NotesBody.Path? = nil) -> some View {
        if !points.isEmpty {
            VStack(alignment: .leading, spacing: 9) {
                if draft != nil, let title { EditText(text: name, font: .round(13)) { edit($0, title) } }
                else { NotesHead(name) }
                ForEach(points) { point in
                    if draft != nil { EditText(text: point.text) { edit($0, point.path) } }
                    else {
                        PointRow(text: point.text, quote: point.quote, symbol: symbol,
                                 time: point.lines.first.flatMap(time),
                                 isScreen: point.lines.first.map(transcript.isScreen) ?? false, show: { point.lines.first.map(show) })
                    }
                }
            }
        }
    }

    @ViewBuilder private func marks(_ marks: [MeetingMark]) -> some View {
        if !marks.isEmpty {
            VStack(alignment: .leading, spacing: 9) {
                NotesHead("My notes")
                HStack(spacing: 11) {
                    Capsule().fill(Palette.accent.opacity(0.55)).frame(width: 3)
                    VStack(alignment: .leading, spacing: 7) {
                        ForEach(Array(marks.enumerated()), id: \.offset) { _, mark in MarkRow(mark: mark) }
                    }
                }
                .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    private func time(_ line: Ref) -> String? { transcript.time(of: line).map(Say.clock(seconds:)) }

    /// Once there are notes, what was known before is folded away.
    @ViewBuilder private var briefBefore: some View {
        if let brief = reply.brief, body_ != nil {
            DisclosureGroup(isExpanded: $showsBrief) { BriefText(brief: brief, actions: briefActions).padding(.top, 12) } label: {
                NotesHead("Brief before the meeting")
            }
        }
    }

    private var briefActions: BriefActions {
        BriefActions(open: { NSWorkspace.shared.open($0) }, openMeeting: { router.detail = $0.description })
    }

    /// What Nova answered during the call, folded away: useful later, but not the notes.
    @ViewBuilder private var answers: some View {
        let cards = (reply.cards ?? []).filter { $0.dismissedAt == nil && !($0.text ?? "").isEmpty }
        if !cards.isEmpty {
            DisclosureGroup(isExpanded: $showsAnswers) {
                VStack(alignment: .leading, spacing: 18) {
                    ForEach(cards, id: \.id) { card in
                        VStack(alignment: .leading, spacing: 5) {
                            HStack(alignment: .firstTextBaseline, spacing: 8) {
                                Text(CardView.question(of: card)).font(.body(12.5)).foregroundStyle(Palette.ink2)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .directed(by: CardView.question(of: card))
                                if let line = card.lines?.first, let time = time(line) {
                                    TimeChip(text: time, isScreen: transcript.isScreen(line)) { show(line) }
                                }
                            }
                            AnswerText(text: .whole(card.text ?? ""), lead: .body)
                        }
                    }
                }
                .padding(.top, 12)
            } label: {
                NotesHead("Help during the call (\(cards.count))")
            }
        }
    }

    @ViewBuilder private var cost: some View {
        if let cost = reply.costUsd ?? meeting.costUsd, cost > 0 {
            Text("This meeting cost \(cost.formatted(.currency(code: "USD").precision(.fractionLength(2...3)))).")
                .font(.body(12)).foregroundStyle(Palette.ink3)
        }
    }

    // MARK: Asking

    private var askBar: some View {
        AskBar(question: question, model: model, about: meeting.id, show: show)
            .padding(.horizontal, gap).padding(.bottom, 16)
            .frame(maxWidth: Page.meetings.column).frame(maxWidth: .infinity)
            .overFade()
    }

    // MARK: Changing

    @ViewBuilder private var tools: some View {
        if draft != nil {
            HStack(spacing: 8) {
                Button("Cancel") { draft = nil }.buttonStyle(ToolbarKey())
                Button("Save", action: save).buttonStyle(AccentPill()).font(.body(13)).keyboardShortcut("s")
            }
        } else {
            HStack(spacing: 4) {
                if let notes = body_ {
                    SymbolButton("Edit the notes", "pencil") { draft = notes }
                    SymbolButton("Have the notes written again, your way", "wand.and.sparkles") { isRewriting = true }
                        .popover(isPresented: $isRewriting, arrowEdge: .bottom) {
                            RewriteBox { isRewriting = false; rewrite($0) }
                        }
                    SymbolButton("Copy the notes as Markdown", "doc.on.doc") { copy(notes) }
                }
                SymbolButton(showsTranscript ? "Hide the transcript" : "Show the transcript", "text.quote") { showsTranscript.toggle() }
                more
            }
            .padding(.horizontal, 6).frame(height: 34)
            .novaGlass(.capsule)
        }
    }

    private var more: some View {
        Menu {
            Button("Draft a follow-up email", systemImage: "envelope") {
                question.ask("Draft a short follow-up email to the people in this meeting: what was decided, who does what, and what is still open.",
                             about: meeting.id, model)
            }
            if (reply.notes?.version ?? 1) > 1 {
                Button("Earlier versions", systemImage: Icon.history.rawValue) {
                    router.sheet = SidePanel("Versions of the notes", detail: meeting.name) {
                        NotesVersions(model: model, path: path, newest: reply.notes?.version ?? 0) { router.sheet = nil }
                    }
                }
            }
            if let page = reply.page, !page.isEmpty {
                Button("Show in Finder", systemImage: "folder") { reveal(page) }
            }
            Divider()
            Button("Delete meeting\u{2026}", systemImage: "trash", role: .destructive) { isDeleting = true }
        } label: {
            Image(systemName: "ellipsis").font(.system(size: 12, weight: .semibold)).foregroundStyle(Palette.ink2)
                .frame(width: 26, height: 26).contentShape(.circle)
        }
        .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden).fixedSize()
        .help("More").accessibilityLabel("More")
    }

    private var gap: CGFloat { pageGap(router.pageWidth) }

    /// The meeting's page in Nova's memory, a file other programs can read.
    private func reveal(_ page: String) {
        guard FileManager.default.fileExists(atPath: page) else { return model.show("The page is not written yet.", isProblem: true) }
        NSWorkspace.shared.activateFileViewerSelecting([URL(filePath: page)])
    }

    private func edit(_ text: String, _ path: NotesBody.Path) { draft?.set(text, at: path) }

    private func save() {
        guard let notes = draft?.cleaned else { return }
        Task {
            if await model.change("PUT", "\(path)/notes", ["body": notes.raw], done: "Saved")?.ok != false { draft = nil }
        }
    }

    private func rewrite(_ instruction: String) {
        Task { await model.change("POST", "\(path)/notes/rewrite", instruction.isEmpty ? [:] : ["instruction": .string(instruction)]) }
    }

    private func answer(_ action: MeetingAction, _ isAccepted: Bool) {
        Task {
            await model.change("POST", "\(path)/actions/\(action.id)", ["action": isAccepted ? "accept" : "decline"],
                               done: isAccepted ? "Added to your tasks" : "")
        }
    }

    private func copy(_ notes: NotesBody) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(notes.markdown(meeting: meeting, actions: reply.actions ?? [], marks: reply.marks ?? []),
                                       forType: .string)
        model.show("Copied as Markdown")
    }
}

/// The title of a part of the notes, as in the morning brief.
private struct NotesHead: View {
    let title: String
    init(_ title: String) { self.title = title }

    var body: some View {
        Text(title).font(.round(13)).foregroundStyle(Palette.accentInk).directed(by: title).accessibilityAddTraits(.isHeader)
    }
}

private struct StateRow: View {
    let symbol: String
    let text: String
    var button: String?
    var action: () -> Void = {}

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: symbol).foregroundStyle(Palette.ink2).accessibilityHidden(true)
            Text(text)
            Spacer(minLength: 8)
            if let button { Button(button, action: action).buttonStyle(.nova) }
        }
        .padding(.horizontal, 16).padding(.vertical, 12)
        .background(Palette.fill, in: .rect(cornerRadius: 12, style: .continuous))
    }
}

/// One point, with the moment it was said. The quote behind it shows as help.
private struct PointRow: View {
    let text: String
    let quote: String
    let symbol: String?
    let time: String?
    let isScreen: Bool
    let show: () -> Void

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 9) {
            Image(systemName: symbol ?? "circle.fill")
                .font(.system(size: symbol == nil ? 5 : 12.5, weight: .medium))
                .foregroundStyle(Palette.accent.opacity(symbol == nil ? 0.55 : 1)).frame(width: 16)
                .alignmentGuide(.firstTextBaseline) { $0[.firstTextBaseline] + (symbol == nil ? 2 : 0) }
                .accessibilityHidden(true)
            Text(Prose.inline(text)).font(.body(14.5)).lineSpacing(3.5).textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
            if let time { TimeChip(text: time, isScreen: isScreen, action: show).help(quote.isEmpty ? "Show this in the transcript" : "\u{201C}\(quote)\u{201D}") }
        }
        .directed(by: text)
        .accessibilityElement(children: .contain)
    }
}

/// What to do after the meeting. Nothing becomes a task before the user says so.
private struct ActionList: View {
    let actions: [MeetingAction]
    let show: ((Ref) -> Void)?
    let answer: (MeetingAction, Bool) -> Void

    var body: some View {
        let mine = actions.filter { $0.mine == true }, others = actions.filter { $0.mine != true }
        VStack(alignment: .leading, spacing: 22) {
            if !mine.isEmpty { TitledGroup(title: "For you") { ForEach(mine, content: row) } }
            if !others.isEmpty { TitledGroup(title: "For others") { ForEach(others, content: row) } }
        }
    }

    private func row(_ action: MeetingAction) -> some View {
        let isAccepted = action.state == "accepted", isDeclined = action.state == "no"
        return HStack(alignment: .firstTextBaseline, spacing: 9) {
            Image(systemName: isAccepted ? "checkmark.circle.fill" : "circle")
                .foregroundStyle(isAccepted ? Palette.ok : Palette.ink3).frame(width: 16)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text(Prose.inline(action.text)).lineSpacing(2).textSelection(.enabled)
                if !detail(action).isEmpty { Text(detail(action)).font(.body(12)).foregroundStyle(Palette.ink3) }
            }
            .opacity(isDeclined ? 0.5 : 1)
            .frame(maxWidth: .infinity, alignment: .leading)
            .directed(by: action.text)
            if isAccepted {
                Chip("In your tasks", .good)
            } else {
                Button(action.mine == true ? "Add to my tasks" : "Follow up") { answer(action, true) }.buttonStyle(.nova(.plain, isSmall: true))
                    .help("Add this to your tasks")
                if !isDeclined { Button("No") { answer(action, false) }.buttonStyle(.nova(.quiet, isSmall: true)).help("Not a task") }
            }
            if let show, let line = action.lines?.first {
                SymbolButton("Show in the transcript", "text.quote") { show(line) }
                    .help((action.quote ?? "").isEmpty ? "Show in the transcript" : "\u{201C}\(action.quote!)\u{201D}")
            }
        }
        .modifier(RowSpace())
        .accessibilityElement(children: .contain)
    }

    private func detail(_ action: MeetingAction) -> String {
        let due = Say.due(action.due)
        return [action.mine == true ? nil : action.owner, due.isEmpty ? nil : due,
                action.confirmed == false ? "not confirmed" : action.stated == false ? "not said outright" : nil]
            .compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " \u{00B7} ")
    }
}

private struct EditText: View {
    let text: String
    var font: Font = .body(14.5)
    let save: (String) -> Void
    @FocusState private var isFocused: Bool

    var body: some View {
        TextField("Empty lines are removed", text: Binding(get: { text }, set: { save($0) }), axis: .vertical)
            .textFieldStyle(.plain).font(font).lineSpacing(3).focused($isFocused)
            .directed(by: text)
            .padding(.horizontal, 10).padding(.vertical, 7)
            .fieldFace(isFocused: isFocused)
    }
}

private struct RewriteBox: View {
    let rewrite: (String) -> Void
    @ViewState private var text = ""
    @FocusState private var isFocused: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Rewrite the notes").font(.round(15))
            TextField("Shorter, by person, in Arabic\u{2026}", text: $text, axis: .vertical)
                .textFieldStyle(.plain).lineLimit(2...5).focused($isFocused).onSubmit { rewrite(text) }
                .padding(.horizontal, 10).padding(.vertical, 8).fieldFace(isFocused: isFocused)
            HStack {
                Text("The old version is kept.").font(.body(12)).foregroundStyle(Palette.ink3)
                Spacer()
                Button("Rewrite") { rewrite(text) }.buttonStyle(.nova(.primary)).keyboardShortcut(.defaultAction)
            }
        }
        .padding(16).frame(width: 340)
        .onAppear { isFocused = true }
    }
}

/// Ask about this meeting. The answer opens above the field and stays until it is closed.
private struct AskBar: View {
    let question: AskedQuestion
    let model: AppModel
    let about: Ref
    let show: (Ref) -> Void
    @ViewState private var text = ""
    @ViewState private var height: CGFloat = 0

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if question.isAsked {
                ScrollView {
                    AskedAnswer(question: question, model: model) { $0.lineId.map(show) }
                        .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { height = $0 }
                }
                .scrollBounceBehavior(.basedOnSize)
                .frame(height: min(max(44, height), 320))
                .padding(.top, 4)
                Hairline()
            }
            HStack(spacing: 10) {
                NovaFace(size: 22)
                TextField("Ask about this meeting", text: $text, prompt: Text("Ask about this meeting").foregroundStyle(Palette.ink2),
                          axis: .vertical)
                    .textFieldStyle(.plain).lineLimit(1...4).onSubmit(ask).directed(by: text)
                if question.isAsked, text.isEmpty {
                    SymbolButton("Close the answer", "xmark") { question.clear() }
                } else if !text.isEmpty {
                    Button("Ask", action: ask).buttonStyle(AccentPill())
                }
            }
            .frame(minHeight: 26)
        }
        .padding(.horizontal, 14).padding(.vertical, 8)
        .novaGlass(RoundedRectangle(cornerRadius: 22, style: .continuous), strength: 0.8)
        .animation(.smooth(duration: 0.25), value: question.isAsked)
    }

    private func ask() {
        question.ask(text, about: about, model)
        text = ""
    }
}
