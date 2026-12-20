import AppKit
import SwiftUI

/// One answer. What was asked is small above it; the words to use are large.
struct CardView: View {
    let card: LiveCard
    let meeting: MeetingModel
    let state: MeetingState
    let actions: MeetingWindowActions
    /// The newest answer offers what people ask for next; the others show that only under the pointer.
    var isNewest = false
    @ViewState private var isHovered = false
    @ViewState private var isCopied = false

    var body: some View {
        HStack(alignment: .top, spacing: 9) {
            NovaFace(size: 20).padding(.top, 1)
            VStack(alignment: .leading, spacing: 6) {
                header
                answer
                if card.status == .failed { failure }
                if !card.isWorking, !card.isEmpty { footer }
            }
        }
        .padding(.horizontal, 12).padding(.vertical, 10)
        .background(Palette.surface.opacity(isNewest ? 0.6 : isHovered ? 0.35 : 0), in: .rect(cornerRadius: 14, style: .continuous))
        .contentShape(.rect)
        .onHover { isHovered = $0 }
        .contextMenu {
            CardMenu(card: card, canAsk: meeting.isOn, ask: ask, think: { meeting.help("follow", about: card, thinks: true) }, copy: copy, continues: { state.continues = card },
                     act: { meeting.act($0, on: card) })
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel(question)
        .accessibilityAction(named: "Copy", copy)
        .accessibilityAction(named: "Dismiss") { meeting.act(.dismiss, on: card) }
    }

    private var header: some View {
        HStack(alignment: .firstTextBaseline, spacing: 6) {
            if card.card.pinned == true {
                Image(systemName: "pin.fill").text(.subheadline).quiet().accessibilityLabel("Pinned")
            }
            Text(question).text(.callout).quiet().lineLimit(2)
                .frame(maxWidth: .infinity, alignment: .leading)
                .directed(by: question)
        }
        .frame(minHeight: 22)
        .overlay(alignment: .trailing) {
            // Over the question, not beside it, so nothing moves when the pointer comes.
            if isHovered || state.pointed == card.id {
                HStack(spacing: 0) {
                    if card.isWorking {
                        SymbolButton("Stop", "stop.fill") { meeting.act(.cancel, on: card) }
                    } else {
                        if meeting.isOn {
                            SymbolButton("Think harder", "brain") {
                                meeting.help("follow", about: card, thinks: true)
                            }
                            SymbolButton("Ask about this", "arrow.turn.down.right") { state.continues = card }
                        }
                        SymbolButton(isCopied ? "Copied" : "Copy", isCopied ? "checkmark" : "doc.on.doc", action: copy)
                        SymbolButton(card.card.pinned == true ? "Unpin" : "Pin",
                                     card.card.pinned == true ? "pin.slash" : "pin") {
                            meeting.act(card.card.pinned == true ? .unpin : .pin, on: card)
                        }
                    }
                    SymbolButton("Dismiss", "xmark") { meeting.act(.dismiss, on: card) }
                }
                // Solid: a material inside glass lets the question shine through the symbols.
                .background(Palette.surface, in: .capsule)
                .overlay { Capsule().strokeBorder(Palette.line, lineWidth: 0.5) }
                .transition(.opacity)
            }
        }
        .animation(.easeOut(duration: 0.12), value: isHovered)
    }

    /// What was asked, or the name of the button.
    private var question: String { Self.question(of: card.card) }

    static func question(of card: MeetingCard) -> String {
        if let question = card.question, !question.isEmpty { return question }
        return switch card.kind {
        case "say": "What to say"
        case "catch_up": "Catch up"
        case "recap": "So far"
        case "questions": "Worth asking"
        case "explain": "Explained"
        case "screen": "On your screen"
        default: "Answer"
        }
    }

    @ViewBuilder private var answer: some View {
        if card.isEmpty, card.isWorking {
            HStack(spacing: 8) {
                ThinkingDots()
                Text(card.status == .checking ? "Checking" : "Thinking").quiet()
            }
            .frame(minHeight: 24)
            .accessibilityElement(children: .combine)
        } else if !card.isEmpty {
            AnswerText(text: card.text)
                .opacity(card.isBeingReplaced ? 0.45 : 1)
            if card.status == .checking {
                HStack(spacing: 6) {
                    ThinkingDots()
                    Text("Checking this").text(.callout).quiet()
                }
                .accessibilityElement(children: .combine)
            }
        }
    }

    private var failure: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Label((card.card.error ?? "").isEmpty ? "No answer came back." : card.card.error!,
                  systemImage: "exclamationmark.triangle.fill")
                .labelStyle(Warning())
            Spacer(minLength: 4)
            if !meeting.isOn {
                EmptyView()                      // after the call, questions go to the meeting's page
            } else if card.card.errorCode == "cost" {
                // Past the limit the user set: one more yes, for this answer only.
                Button("Answer anyway") { again() }.buttonStyle(QuietPill()).text(.callout).fixedSize()
            } else {
                Button("Try again") { meeting.act(.retry, on: card) }.buttonStyle(QuietPill()).text(.callout).fixedSize()
            }
        }
    }

    @ViewBuilder private var footer: some View {
        let sources = card.card.sources ?? []
        let time = card.card.lines?.first.flatMap(lineTime)
        let asksMore = isNewest && meeting.isOn
        if asksMore || !sources.isEmpty || time != nil {
            Wrap(spacing: 5) {
                if asksMore {
                    follow("Shorter", "shorter") { ask(nil, .short) }
                    follow("More", "more") { ask(nil, .long) }
                    follow("Another way", "again") { ask("Say it differently", nil) }
                }
                if let time, let line = card.card.lines?.first { TimeChip(text: time, isScreen: meeting.transcript.isScreen(line)) { state.show(line: line) } }
                ForEach(sources, id: \.self) { source in
                    let title = source.title ?? ""
                    if let id = source.meetingId {
                        SourceChip(name: title, symbol: "waveform", title: title) { actions.openMeeting(id) }
                    } else if let url = source.url.flatMap(URL.init(string:)), let host = url.host() {
                        SourceChip(name: host.hasPrefix("www.") ? String(host.dropFirst(4)) : host, symbol: "globe",
                                   title: title.isEmpty ? host : title) { actions.openLink(url) }
                    } else if !title.isEmpty {
                        SourceChip(name: title, symbol: "doc.text", title: title).allowsHitTesting(false)
                    }
                }
            }
            .padding(.top, 3)
        }
    }

    private func follow(_ title: LocalizedStringKey, _ id: String, _ action: @escaping () -> Void) -> some View {
        Button(title, action: action).buttonStyle(FollowStyle())
    }

    private func ask(_ text: String?, _ length: MeetingModel.Length?) {
        meeting.help("follow", text: text, about: card, length: length)
    }

    private func again() {
        let old = card.card
        let parent = old.parentId.flatMap { id in meeting.cards.first { $0.id == id } }
        meeting.act(.dismiss, on: card)
        meeting.help(old.kind ?? "ask", text: old.question, about: parent, seesScreen: old.kind == "screen", paysMore: true)
    }

    private func lineTime(_ id: Ref) -> String? {
        meeting.transcript.time(of: id).map(Say.clock(seconds:))
    }

    private func copy() {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(card.card.text ?? "", forType: .string)
        isCopied = true
        Task { try? await Task.sleep(for: .seconds(1.5)); isCopied = false }
    }
}

private struct CardMenu: View {
    let card: LiveCard
    /// After the call questions go to the meeting's page.
    let canAsk: Bool
    let ask: (String?, MeetingModel.Length?) -> Void
    let think: () -> Void
    let copy: () -> Void
    let continues: () -> Void
    let act: (MeetingModel.CardAction) -> Void

    var body: some View {
        Button("Copy", action: copy)
        if canAsk {
            Divider()
            Button("Shorter") { ask(nil, .short) }
            Button("More") { ask(nil, .long) }
            Button("Another way") { ask("Say it differently", nil) }
            Button("Think harder") { think() }
            Button("Ask about this", action: continues)
        }
        Divider()
        Button(card.card.pinned == true ? "Unpin" : "Pin") { act(card.card.pinned == true ? .unpin : .pin) }
        Button("Dismiss") { act(.dismiss) }
    }
}

private struct FollowStyle: ButtonStyle {
    @ViewState private var isHovered = false

    func makeBody(configuration: Configuration) -> some View {
        configuration.label.text(.callout)
            .padding(.horizontal, 9).padding(.vertical, 3)
            .foregroundStyle(isHovered ? Palette.accentInk : Palette.ink2)
            .background(isHovered ? Palette.accentSoft2 : Palette.badge, in: .capsule)
            .opacity(configuration.isPressed ? 0.6 : 1)
            .contentShape(.capsule)
            .onHover { isHovered = $0 }
    }
}

private struct SourceChip: View {
    let name: String
    let symbol: String
    let title: String
    var action: () -> Void = {}

    var body: some View {
        Button(action: action) {
            Label(name, systemImage: symbol)
                .text(.subheadline).lineLimit(1)
                .padding(.horizontal, 7).padding(.vertical, 3)
                .background(Palette.badge, in: .capsule)
                .contentShape(.capsule)
        }
        .buttonStyle(.plain).quiet()
        .help(title)
        .accessibilityLabel("Source: \(title)")
    }
}

/// Small pieces side by side, on as many lines as they need.
struct Wrap: Layout {
    var spacing: CGFloat = 6

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        rows(subviews, proposal.width ?? .infinity).size
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        for (view, spot) in zip(subviews, rows(subviews, bounds.width).spots) {
            view.place(at: CGPoint(x: bounds.minX + spot.minX, y: bounds.minY + spot.minY), proposal: .init(spot.size))
        }
    }

    private func rows(_ subviews: Subviews, _ width: CGFloat) -> (spots: [CGRect], size: CGSize) {
        var spots: [CGRect] = [], x: CGFloat = 0, y: CGFloat = 0, tall: CGFloat = 0, widest: CGFloat = 0
        var row = 0
        // The pieces of one line stand on the same middle, whatever their height.
        func level() { for i in row..<spots.count { spots[i].origin.y = y + (tall - spots[i].height) / 2 } }
        for view in subviews {
            let size = view.sizeThatFits(.init(width: width, height: nil))
            if x > 0, x + size.width > width { level(); (x, y, tall, row) = (0, y + tall + spacing, 0, spots.count) }
            spots.append(CGRect(origin: CGPoint(x: x, y: y), size: size))
            x += size.width + spacing
            (tall, widest) = (max(tall, size.height), max(widest, x - spacing))
        }
        level()
        return (spots, CGSize(width: widest, height: y + tall))
    }
}
