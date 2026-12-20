import SwiftUI

struct TodayPage: View {
    let model: AppModel
    let router: Router

    struct Day: Sendable { var notices: [Notice]; var waiting: [TaskItem] }

    var body: some View {
        Loading(model: model, areas: ["notices", "tasks"]) { api in
            async let notices: NoticesReply = api.get("notices", ["limit": "60"])
            async let waiting: TasksReply = api.get("tasks", ["status": "waiting_on_user"])
            return Day(notices: try await notices.notices, waiting: try await waiting.tasks)
        } content: { DayView(model: model, router: router, day: $0) }
            .atToolbarEnd {
                Button("Brief me now", systemImage: Icon.today.rawValue) { model.briefNow() }.buttonStyle(ToolbarKey())
            }
    }
}

private struct DayView: View {
    let model: AppModel
    let router: Router
    let day: TodayPage.Day

    private var brief: Notice? { day.notices.first { $0.kind == "brief" } }

    var body: some View {
        PageScroll(page: .today) { width in
            PageHead(title: greeting, about: Date.now.formatted(.dateTime.weekday(.wide).day().month(.wide)))
            let isWide = width >= 820
            let layout = isWide ? AnyLayout(HStackLayout(alignment: .top, spacing: 24))
                : AnyLayout(VStackLayout(alignment: .leading, spacing: 24))
            layout {
                BriefCard(brief: brief)
                VStack(alignment: .leading, spacing: 26) {
                    attention
                    waiting
                    earlier
                }
                .frame(width: isWide ? max(300, width * 0.32) : nil, alignment: .leading)
            }
        }
        .task(id: brief?.id) {
            // Seen is read: opening Today clears the brief from the count.
            if let brief, !brief.read { let _: Reply? = try? await model.api.send("POST", "notices/\(brief.id)/read") }
        }
    }

    private var greeting: String {
        switch Calendar.current.component(.hour, from: .now) {
        case 5..<12: "Good morning"
        case 12..<18: "Good afternoon"
        default: "Good evening"
        }
    }

    private var attention: some View {
        let open = day.notices.filter { $0.kind != "brief" && !$0.read }
            .sorted { ($0.isUrgent ? 1 : 0, $0.ts ?? 0) > ($1.isUrgent ? 1 : 0, $1.ts ?? 0) }
        return VStack(alignment: .leading, spacing: 10) {
            ColumnHead(title: "Needs your attention", count: open.count)
            if open.isEmpty { EmptyBox("Nothing needs you right now.") }
            ForEach(open) { notice in
                NoticeCard(notice: notice) { Task { await model.change("POST", "notices/\(notice.id)/read") } }
            }
        }
    }

    private var waiting: some View {
        VStack(alignment: .leading, spacing: 10) {
            ColumnHead(title: "Waiting on you", count: day.waiting.count) {
                if !day.waiting.isEmpty { Button("Open tasks") { router.page = .tasks }.buttonStyle(LinkButton(size: 13)) }
            }
            if day.waiting.isEmpty { EmptyBox("Nothing is waiting on you.") } else {
                RowGroup {
                    ForEach(day.waiting.prefix(5)) { task in
                        HStack(alignment: .firstTextBaseline, spacing: 10) {
                            Dot(colour: Palette.star).alignmentGuide(.firstTextBaseline) { $0[.bottom] + 1 }
                            VStack(alignment: .leading, spacing: 2) {
                                Text(task.title).fixedSize(horizontal: false, vertical: true)
                                if !task.details.isEmpty {
                                    Text(task.details).font(.body(12.5)).foregroundStyle(Palette.ink3)
                                        .fixedSize(horizontal: false, vertical: true)
                                }
                            }
                        }
                        .padding(.horizontal, 16).padding(.vertical, 10)
                        .accessibilityElement(children: .combine)
                    }
                }
            }
        }
    }

    @ViewBuilder private var earlier: some View {
        let read = day.notices.filter { $0.kind != "brief" && $0.read }.prefix(4)
        if !read.isEmpty {
            VStack(alignment: .leading, spacing: 10) {
                ColumnHead(title: "Earlier")
                ForEach(read) { NoticeCard(notice: $0) }
            }
        }
    }
}

private struct NoticeCard: View {
    let notice: Notice
    var markRead: (() -> Void)?

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline, spacing: 7) {
                if !notice.read {
                    Dot(colour: notice.isUrgent ? Palette.danger : Palette.star).alignmentGuide(.firstTextBaseline) { $0[.bottom] + 1 }
                }
                Text(notice.title).font(.body(14, notice.read ? .medium : .semibold))
                    .foregroundStyle(notice.read ? Palette.ink2 : Palette.ink)
                    .accessibilityLabel(notice.isUrgent ? "Urgent: \(notice.title)" : notice.title)
                    .frame(maxWidth: .infinity, alignment: .leading)
                Text(Say.ago(notice.ts)).font(.body(12)).foregroundStyle(Palette.ink3).fixedSize()
            }
            if !notice.body.isEmpty { Text(notice.body).lineSpacing(3).foregroundStyle(Palette.ink2).textSelection(.enabled) }
            if let markRead {
                Button("Mark as read", action: markRead).buttonStyle(.nova(.quiet)).padding(.leading, -8).padding(.top, 2)
            }
        }
        .padding(.horizontal, 16).padding(.vertical, 12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .modifier(NoticeFace(isRead: notice.read, isUrgent: notice.isUrgent))
    }
}

private struct NoticeFace: ViewModifier {
    let isRead: Bool
    let isUrgent: Bool

    func body(content: Content) -> some View {
        if isRead {
            content.overlay { RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(Palette.line, lineWidth: 1) }
        } else {
            content.card(radius: 12, ring: isUrgent ? Palette.danger.opacity(0.28) : nil)
        }
    }
}

private struct BriefCard: View {
    let brief: Notice?

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let brief {
                HStack(spacing: 8) {
                    IconView(.today, size: 16)
                    Text(Say.day(brief.ts ?? 0) == "Today" ? "Morning brief, \(Say.time(brief.ts))"
                         : "Last brief, \(Say.day(brief.ts ?? 0)) at \(Say.time(brief.ts))")
                }
                .font(.body(12)).foregroundStyle(Palette.ink3).padding(.bottom, 8)
                title(brief.title.isEmpty ? "Your morning brief" : brief.title)
                ProseView(blocks: Prose.brief(brief.body), hasLead: true)
            } else {
                title("No brief yet")
                Text("Nova gives a short brief each morning: your calendar, mail that matters, and anything waiting on you. "
                     + "Ask for one any time with Brief me now.").lineSpacing(3.5).foregroundStyle(Palette.ink2)
            }
        }
        .padding(EdgeInsets(top: 24, leading: 28, bottom: 26, trailing: 28))
        .frame(maxWidth: .infinity, alignment: .leading)
        .card()
        .overlay(alignment: .top) {
            LinearGradient(stops: [.init(color: Color(red: 0.616, green: 0.549, blue: 0.984), location: 0),
                                   .init(color: Color(red: 0.416, green: 0.341, blue: 0.902), location: 0.6),
                                   .init(color: Palette.sun, location: 1)], startPoint: .leading, endPoint: .trailing)
                .frame(height: 3).opacity(0.85)
        }
        .clipShape(BottomShadowClip())
    }

    private func title(_ words: String) -> some View {
        Text(words).font(.round(20)).padding(.bottom, 14).accessibilityAddTraits(.isHeader)
    }
}

/// Cuts the coloured line to the card's round corners and leaves room for the shadow below.
private nonisolated struct BottomShadowClip: Shape {
    func path(in rect: CGRect) -> Path {
        var path = Path(roundedRect: rect, cornerRadius: 14, style: .continuous)
        path.addRect(CGRect(x: rect.minX - 40, y: rect.minY + 14, width: rect.width + 80, height: rect.height + 40))
        return path
    }
}
