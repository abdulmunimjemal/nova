import SwiftUI

/// Everything said, as one long conversation: a line for each day, Nova's words beside its face, yours in a bubble.
struct ThreadPage: View {
    let model: AppModel
    let router: Router
    @ViewState private var search = ""
    @ViewState private var query = ""
    @ViewState private var count = 8

    var body: some View {
        Group { if query.isEmpty { journal } else { results } }
            .search($search, "Search everything you and Nova said", wantsKeyboard: Bindable(router).wantsSearch)
            .task(id: search) {
                if !search.isEmpty { try? await Task.sleep(for: .milliseconds(220)) }
                if !Task.isCancelled { query = search.trimmingCharacters(in: .whitespaces) }
            }
    }

    private var journal: some View {
        Loading(model: model, areas: ["thread"], key: "\(count)") { [count] api in
            try await api.get("thread", ["limit": "\(count)"]) as ThreadReply
        } content: { thread in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    if thread.hasMore {
                        Button("Show earlier conversations") { count = min(50, count + 8) }.buttonStyle(.nova)
                            .frame(maxWidth: .infinity).padding(EdgeInsets(top: 18, leading: 0, bottom: 6, trailing: 0))
                    }
                    if thread.sessions.isEmpty {
                        EmptyBox("Nothing here yet. Say \u{201C}Hey Nova\u{201D} and your conversations will show up here.")
                    }
                    ForEach(Array(thread.sessions.enumerated()), id: \.element.id) { index, session in
                        let day = Say.day(session.started ?? 0)
                        if index == 0 || day != Say.day(thread.sessions[index - 1].started ?? 0) { DayLine(day: day) }
                        SessionView(session: session).padding(.top, 22)
                    }
                }
                .padding(EdgeInsets(top: 6, leading: pageGap(router.pageWidth), bottom: 24, trailing: pageGap(router.pageWidth)))
                .frame(maxWidth: Page.thread.column).frame(maxWidth: .infinity)
            }
            .defaultScrollAnchor(.bottom)
            .safeAreaBar(edge: .bottom) { TalkPill() }
        }
    }

    private var results: some View {
        Loading(model: model, areas: ["thread"], key: query) { [query] api in
            try await api.get("search", ["q": query, "limit": "40"]) as HitsReply
        } content: { found in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 2) {
                    if found.hits.isEmpty {
                        EmptyBox("Nothing matches \u{201C}\(query)\u{201D}. Try fewer or different words.").padding(.top, 8)
                    } else {
                        Text(found.hits.count == 1 ? "1 match" : "\(found.hits.count) matches")
                            .font(.body(12.5)).foregroundStyle(Palette.ink3).padding(.vertical, 8)
                    }
                    ForEach(found.hits) { hit in HitRow(hit: hit, query: query) { open(hit) } }
                }
                .padding(EdgeInsets(top: 8, leading: pageGap(router.pageWidth), bottom: 80, trailing: pageGap(router.pageWidth)))
                .frame(maxWidth: Page.thread.column).frame(maxWidth: .infinity)
            }
        }
    }

    private func open(_ hit: Hit) {
        router.sheet = SidePanel(hit.sessionTitle.isEmpty ? "Conversation" : hit.sessionTitle,
                                 detail: hit.ts.map(Say.moment) ?? "") { SessionPanel(model: model, hit: hit) }
    }
}

/// Floats over the end of the thread.
private struct TalkPill: View {
    var body: some View {
        HStack(spacing: 7) {
            IconView(.mic, size: 15).foregroundStyle(Palette.accent)
            Text("Say \u{201C}Hey Nova\u{201D} to talk").font(.body(12.5, .medium)).foregroundStyle(Palette.ink2)
        }
        .padding(.horizontal, 16).frame(height: 34)
        .novaGlass(.capsule)
        .padding(.bottom, 16)
        .frame(maxWidth: .infinity)
        .overFade()
        .allowsHitTesting(false)
    }
}

/// A day's name between two hairlines.
private struct DayLine: View {
    let day: String

    var body: some View {
        HStack(spacing: 14) {
            Rectangle().fill(Palette.line2).frame(height: 0.5)
            Text(day).font(.round(12)).kerning(0.2).foregroundStyle(Palette.ink3).fixedSize()
            Rectangle().fill(Palette.line2).frame(height: 0.5)
        }
        .padding(EdgeInsets(top: 28, leading: 0, bottom: 0, trailing: 0))
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isHeader)
    }
}

private struct HitRow: View {
    let hit: Hit
    let query: String
    let open: () -> Void
    @ViewState private var isHovered = false

    var body: some View {
        Button(action: open) {
            VStack(alignment: .leading, spacing: 3) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(hit.sessionTitle.isEmpty ? "Conversation" : hit.sessionTitle)
                        .font(.body(13.5, .semibold)).foregroundStyle(Palette.ink).lineLimit(1)
                    Text(hit.ts.map(Say.moment) ?? "")
                    Text(["user": "You", "nova": "Nova", "summary": "Summary", "event": "Action", "tool": "Action"][hit.role] ?? "")
                }
                .font(.body(12)).foregroundStyle(Palette.ink3)
                Text(Prose.snippet(hit.snippet, query: query)).font(.body(14)).lineSpacing(3.5)
                    .foregroundStyle(Palette.ink2).multilineTextAlignment(.leading)
            }
            .padding(.horizontal, 14).padding(.vertical, 12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(isHovered ? Palette.fill : .clear, in: .rect(cornerRadius: 10))
            .contentShape(.rect)
        }
        .buttonStyle(.plain)
        .onHover { isHovered = $0 }
    }
}

struct SessionView: View {
    let session: Session
    var showsHead = true
    var highlight: Int?

    /// Actions that follow each other share one block; Nova's second line in a row goes without its face.
    private enum Row: Identifiable {
        case actions([Message]), words(Message, hasFace: Bool)
        var id: Int { switch self { case .actions(let all): all[0].id; case .words(let one, _): one.id } }
    }

    private var rows: [Row] {
        var out: [Row] = [], lastRole = ""
        for message in session.messages ?? [] {
            if message.isAction {
                if case .actions(let before) = out.last { out[out.count - 1] = .actions(before + [message]) }
                else { out.append(.actions([message])) }
            } else {
                out.append(.words(message, hasFace: message.role != lastRole))
                lastRole = message.role
            }
        }
        return out
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if showsHead {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(Say.time(session.started)).monospacedDigit().foregroundStyle(Palette.ink3)
                    Text(session.title).font(.body(12, .medium)).foregroundStyle(Palette.ink2)
                }
                .font(.body(12))
                .padding(EdgeInsets(top: 0, leading: 34, bottom: 4, trailing: 0))
                .accessibilityElement(children: .combine)
                .accessibilityAddTraits(.isHeader)
            }
            ForEach(rows) { row in
                switch row {
                case .actions(let all): ActionsView(messages: all)
                case .words(let message, let hasFace):
                    MessageView(message: message, hasFace: hasFace, isHighlighted: message.id == highlight)
                }
            }
        }
    }
}

private struct ActionsView: View {
    let messages: [Message]

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            ForEach(messages) { message in
                let isOnScreen = message.text.lowercased().hasPrefix("on screen")
                HStack(alignment: .firstTextBaseline, spacing: 7) {
                    IconView(isOnScreen ? .screen : .settings, size: 13)
                        .foregroundStyle(isOnScreen ? Palette.accent : Palette.ink3)
                        .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 2 }
                    Text(message.text).font(.body(12.5)).foregroundStyle(Palette.ink3).textSelection(.enabled)
                }
                .accessibilityElement(children: .combine)
            }
        }
        .padding(EdgeInsets(top: 6, leading: 34, bottom: 6, trailing: 0))
    }
}

private struct MessageView: View {
    let message: Message
    let hasFace: Bool
    let isHighlighted: Bool

    var body: some View {
        Group {
            if message.role == "user" {
                words.padding(.horizontal, 13).padding(.vertical, 8)
                    .background(isHighlighted ? Palette.star.opacity(0.3) : Palette.you, in: UnevenRoundedRectangle(
                        topLeadingRadius: 18, bottomLeadingRadius: 18, bottomTrailingRadius: 6, topTrailingRadius: 18,
                        style: .continuous))
                    .frame(maxWidth: 480, alignment: .trailing)
                    .frame(maxWidth: .infinity, alignment: .trailing)
                    .padding(.leading, 90)
                    .accessibilityLabel("You: \(message.text)")
            } else {
                HStack(alignment: .top, spacing: 10) {
                    NovaFace().opacity(hasFace ? 1 : 0).frame(height: hasFace ? 24 : 0, alignment: .top)
                    words.frame(maxWidth: 612, alignment: .leading).padding(.top, 3)
                        .background { RoundedRectangle(cornerRadius: 6).fill(isHighlighted ? Palette.starSoft : .clear).padding(-5) }
                }
                .accessibilityElement(children: .ignore)
                .accessibilityLabel("Nova: \(message.text)")
            }
        }
        .padding(.vertical, 6)
        .help(Say.time(message.ts))
    }

    private var words: some View { Text(message.text).font(.body(15)).lineSpacing(5).textSelection(.enabled) }
}

/// One conversation, opened from a search at the line that matched.
private struct SessionPanel: View {
    let model: AppModel
    let hit: Hit

    var body: some View {
        Loading(model: model, areas: []) { [id = hit.sessionId ?? 0] api in
            try await api.get("sessions/\(id)/messages") as MessagesReply
        } content: { reply in
            ScrollViewReader { reader in
                ScrollView {
                    SessionView(session: Session(id: hit.sessionId ?? 0, title: "", messages: reply.messages),
                                showsHead: false, highlight: hit.messageId)
                        .padding(EdgeInsets(top: 10, leading: 24, bottom: 30, trailing: 24))
                }
                .onAppear { if let id = hit.messageId { reader.scrollTo(id, anchor: .center) } }
            }
        }
    }
}
