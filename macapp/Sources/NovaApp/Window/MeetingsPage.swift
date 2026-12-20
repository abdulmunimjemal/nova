import SwiftUI

/// Every meeting, by day. One field: typing filters the list, Return asks across all meetings.
struct MeetingsPage: View {
    let model: AppModel
    let router: Router
    let showPanel: () -> Void
    @ViewState private var spot: MeetingSpot?
    @ViewState var search = ""
    @ViewState private var query = ""
    @ViewState private var count = 60
    @ViewState private var question = AskedQuestion()
    @ViewState private var coming: [MeetingComing] = []

    var body: some View {
        Group {
            if let spot {
                MeetingPage(model: model, spot: spot, showPanel: showPanel, leave: { self.spot = nil }).id(spot)
            } else {
                everything
            }
        }
        .onAppear(perform: goToDetail)
        .onChange(of: router.detail, goToDetail)
    }

    private func goToDetail() {
        if let address = router.takeDetail() { spot = MeetingSpot(address: address) }
    }

    private var everything: some View {
        Loading(model: model, areas: ["meetings"], key: "\(query) \(count)") { [query, count] api in
            try await api.get("meetings", ["limit": "\(count)", "q": query]) as MeetingsReply
        } content: { reply in
            PageScroll(page: .meetings) { _ in list(reply) }
        }
        .search($search, "Filter, or ask about all meetings") { question.ask(search, about: nil, model) }
        .task(id: model.revision(of: ["meetings"])) {
            let reply: MeetingsComingReply? = try? await model.api.get("meetings/coming")
            coming = reply?.meetings.filter { $0.brief?.meetingId == nil } ?? coming       // one that has begun is in the list
        }
        .task(id: search) {
            if !search.isEmpty { try? await Task.sleep(for: .milliseconds(220)) }
            if !Task.isCancelled { query = search.trimmingCharacters(in: .whitespaces) }
            if search.isEmpty { question = AskedQuestion() }
        }
    }

    @ViewBuilder private func list(_ reply: MeetingsReply) -> some View {
        PageHead(title: "Meetings", about: "The calls Nova helped in: the notes, what to do after them, and every word that was said.")
        if search.isEmpty, !question.isAsked, !coming.isEmpty {
            TitledGroup(title: "Coming up") { ForEach(coming) { ComingRow(model: model, meeting: $0) } }
        }
        if reply.items.isEmpty, search.isEmpty, !question.isAsked {
            EmptyPage("No meetings yet. When Nova helps in a call, the notes are kept here.")
        }
        if question.isAsked {
            AskedAnswer(question: question, model: model, isAcrossMeetings: true) { source in
                if let id = source.meetingId { spot = MeetingSpot(id: id.description, line: source.lineId) }
            }
            .padding(20).card()
        } else if !search.isEmpty {
            Button { question.ask(search, about: nil, model) } label: {
                Label("Ask all meetings: \u{201C}\(search)\u{201D}", systemImage: Icon.skills.rawValue).lineLimit(1)
            }
            .buttonStyle(LinkButton(size: 13.5)).padding(.leading, 4)
        }
        ForEach(days(reply.items), id: \.0) { day, meetings in
            TitledGroup(title: day) {
                ForEach(meetings) { meeting in
                    MeetingRow(meeting: meeting, query: query) { spot = MeetingSpot(id: meeting.id.description, line: $0) }
                }
            }
        }
        if reply.items.isEmpty, !search.isEmpty {
            EmptyBox("No meeting has these words. Press Return to ask about all of them.")
        }
        if let next = reply.next, next != .null {
            Button("Show earlier") { count += 60 }.buttonStyle(.nova).frame(maxWidth: .infinity)
        }
    }

    private func days(_ meetings: [Meeting]) -> [(String, [Meeting])] {
        var out: [(String, [Meeting])] = []
        for meeting in meetings {
            let day = Say.day(meeting.started ?? 0)
            if out.last?.0 == day { out[out.count - 1].1.append(meeting) } else { out.append((day, [meeting])) }
        }
        return out
    }
}

/// A meeting in the calendar. Its brief opens on a card beside the mascot, as it does by itself before the meeting.
private struct ComingRow: View {
    let model: AppModel
    let meeting: MeetingComing
    @ViewState private var isReading = false

    var body: some View {
        let people = (meeting.people ?? []).map(\.name).filter { !$0.isEmpty }.joined(separator: ", ")
        let about = meeting.brief?.about?.text ?? ""
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 3) {
                Text(meeting.title ?? "Meeting").font(.body(14, .semibold)).foregroundStyle(Palette.ink).lineLimit(1)
                if !about.isEmpty { Text(about).foregroundStyle(Palette.ink2).lineLimit(2) }
                Text([Say.until(meeting.starts), people].filter { !$0.isEmpty }.joined(separator: " \u{00B7} "))
                    .font(.body(12)).foregroundStyle(Palette.ink3).lineLimit(1)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            if isReading { ThinkingDots().accessibilityLabel("Reading what there is") }
            else { Button("Brief me", action: read).buttonStyle(.nova(.plain, isSmall: true)) }
            if let url = meeting.joins { Button("Join") { NSWorkspace.shared.open(url) }.buttonStyle(.nova(.quiet, isSmall: true)) }
        }
        .modifier(RowSpace())
        .onChange(of: model.meeting.brief?.key) { _, key in if key == meeting.key { isReading = false } }
    }

    private func read() {
        guard model.meeting.brief?.key != meeting.key else { return }        // its card is up
        isReading = true
        Task {
            let reply = await model.change("POST", "meetings/brief", ["key": .string(meeting.key)])
            if reply?.ok != false, reply != nil { try? await Task.sleep(for: .seconds(90)) }
            isReading = false
        }
    }
}

/// A meeting to open, and the line to show in it.
nonisolated struct MeetingSpot: Hashable, Sendable {
    var id: String
    var line: Ref?

    init(id: String, line: Ref? = nil) { (self.id, self.line) = (id, line) }

    /// "12", or "12#8" for line 8 of meeting 12.
    init(address: String) {
        let parts = address.split(separator: "#", maxSplits: 1).map(String.init)
        self.init(id: parts.first ?? address, line: parts.count > 1 ? Ref(id: parts[1]) : nil)
    }
}

private struct MeetingRow: View {
    let meeting: Meeting
    let query: String
    /// Opens the meeting, at a line when there is one.
    let open: (Ref?) -> Void
    @ViewState private var isHovered = false

    private var isOn: Bool { ["live", "paused", "ending"].contains(meeting.state ?? "") }

    var body: some View {
        Button { open(query.isEmpty ? nil : meeting.match?.lineId) } label: {
            HStack(alignment: .firstTextBaseline, spacing: 16) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(meeting.name).font(.body(14, .semibold)).foregroundStyle(Palette.ink).lineLimit(1).directed(by: meeting.name)
                    if !query.isEmpty, let match = meeting.match { found(match) }
                    else if !detail.isEmpty {
                        Text(detail).lineSpacing(2.5).foregroundStyle(Palette.ink2).lineLimit(2).directed(by: detail)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    if !people.isEmpty { Text(people).font(.body(12)).foregroundStyle(Palette.ink3).lineLimit(1) }
                }
                Spacer(minLength: 0)
                VStack(alignment: .trailing, spacing: 4) {
                    Text(Say.time(meeting.started)).monospacedDigit()
                    if isOn { Chip("Now", .nova) }
                    else if let length = meeting.length { Text(Say.length(length)).foregroundStyle(Palette.ink3) }
                    if let open = meeting.openActions, open > 0 { Chip(open == 1 ? "1 action" : "\(open) actions", .soon) }
                }
                .font(.body(12)).foregroundStyle(Palette.ink2)
                .fixedSize()
            }
            .multilineTextAlignment(.leading)
            .padding(.horizontal, 16).padding(.vertical, 12)
            .background(isHovered ? Palette.hover : .clear)
            .contentShape(.rect)
        }
        .buttonStyle(.plain)
        .onHover { isHovered = $0 }
        .accessibilityElement(children: .combine)
    }

    /// The line that has the words, as it was said.
    private func found(_ match: Meeting.Match) -> some View {
        let who = [match.speaker, match.t.map(Say.clock(seconds:))].compactMap(\.self).filter { !$0.isEmpty }.joined(separator: ", ")
        return VStack(alignment: .leading, spacing: 2) {
            if !who.isEmpty { Text(who).font(.body(12)).foregroundStyle(Palette.ink3).monospacedDigit() }
            Text(Prose.snippet(match.text, query: query)).lineSpacing(2.5).foregroundStyle(Palette.ink2).lineLimit(3)
                .directed(by: match.text)
        }
    }

    private var people: String { (meeting.people ?? []).map(\.name).filter { !$0.isEmpty }.joined(separator: ", ") }

    private var detail: String {
        if let line = meeting.summaryLine, !line.isEmpty { return line }
        return switch meeting.notesState {
        case "writing": "Writing the notes"
        case "waiting": "The notes are waiting for the model"
        case "failed": "The notes could not be written"
        default: meeting.notesReason ?? ""
        }
    }
}

// MARK: - Asking

/// A question about one meeting or all of them, and where its answer arrives.
@Observable
final class AskedQuestion {
    private(set) var text = ""
    private(set) var id: Ref?
    private(set) var problem: String?

    var isAsked: Bool { !text.isEmpty }

    func ask(_ question: String, about meeting: Ref?, _ model: AppModel) {
        let clean = question.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !clean.isEmpty else { return }
        (text, id, problem) = (clean, nil, nil)
        Task {
            do {
                let answer = try await model.meeting.ask(clean, about: meeting)
                if text == clean { id = answer }
            } catch { if text == clean { problem = error.localizedDescription } }
        }
    }

    func clear() { (text, id, problem) = ("", nil, nil) }
}

/// The question, the answer as it arrives, and the moments it rests on.
struct AskedAnswer: View {
    let question: AskedQuestion
    let model: AppModel
    var isAcrossMeetings = false
    let open: (MeetingAnswer.Source) -> Void
    @ViewState private var text = CardText()
    @ViewState private var isCopied = false

    private var answer: MeetingAnswer? { question.id.flatMap { model.meeting.answers[$0] } }
    private var isWorking: Bool {
        question.problem == nil && (answer == nil || [.thinking, .streaming, .checking].contains(answer?.status))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline) {
                Text(question.text).font(.body(12.5)).foregroundStyle(Palette.ink2).directed(by: question.text)
                Spacer(minLength: 8)
                if !isWorking, !text.isEmpty {
                    SymbolButton(isCopied ? "Copied" : "Copy", isCopied ? "checkmark" : "doc.on.doc", action: copy)
                }
            }
            if let problem = question.problem ?? (answer?.status == .failed ? answer?.error ?? "No answer came back." : nil) {
                Label(problem, systemImage: "exclamationmark.triangle.fill").labelStyle(Warning())
            } else if text.isEmpty {
                HStack(spacing: 8) {
                    ThinkingDots()
                    Text(isAcrossMeetings ? "Looking through your meetings" : "Reading the transcript").foregroundStyle(Palette.ink2)
                }
            } else {
                AnswerText(text: text)
            }
            let sources = answer?.sources ?? []
            if !sources.isEmpty, !isWorking {
                Wrap(spacing: 6) {
                    ForEach(sources, id: \.self) { source in TimeChip(text: label(source)) { open(source) } }
                }
            }
        }
        .onChange(of: answer, initial: true) { _, now in
            var next = question.id == nil ? CardText() : text
            next.take(now?.text ?? "", isWhole: !isWorking)
            if next != text { text = next }
        }
    }

    private func label(_ source: MeetingAnswer.Source) -> String {
        let time = source.t.map { Say.clock(seconds: $0) }
        if isAcrossMeetings { return [source.title, time].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: ", ") }
        return time ?? "Transcript"
    }

    private func copy() {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(answer?.text ?? "", forType: .string)
        isCopied = true
        Task { try? await Task.sleep(for: .seconds(1.5)); isCopied = false }
    }
}
