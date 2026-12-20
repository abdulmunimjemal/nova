import SwiftUI

enum Page: String, CaseIterable, Identifiable {
    case thread, today, tasks, meetings, memory, skills, rules, history, settings

    var id: String { rawValue }

    var title: String {
        switch self {
        case .thread: "Thread"
        case .today: "Today"
        case .tasks: "Tasks"
        case .meetings: "Meetings"
        case .memory: "Memory"
        case .skills: "Skills"
        case .rules: "Rules and schedule"
        case .history: "History"
        case .settings: "Settings"
        }
    }

    var icon: Icon {
        switch self {
        case .thread: .thread
        case .today: .today
        case .tasks: .tasks
        case .meetings: .meetings
        case .memory: .memory
        case .skills: .skills
        case .rules: .rules
        case .history: .history
        case .settings: .settings
        }
    }
}

extension Page {
    /// How wide the page's column may become, with the room at its sides.
    var column: CGFloat {
        switch self {
        case .thread: 760
        case .rules, .settings: 780
        case .meetings: 860
        default: 1180
        }
    }
}

/// Which page the window shows. Shared, because Nova and the menu bar can open one by name.
@Observable
final class Router {
    var page: Page = .thread
    /// The item open inside the page, such as a meeting; empty on the page itself.
    var inside = ""
    var title: String { inside.isEmpty ? page.title : inside }
    /// Asks the Thread page to take the keyboard for a search. Taken once.
    var wantsSearch = false
    /// An item to open on the page: a settings group, a task, a run or a skill. Taken once.
    var detail: String?
    /// How wide the page beside the sidebar is now.
    var pageWidth: CGFloat = 900
    /// From the page's edge to its column, which the toolbar follows too.
    var inset: CGFloat { max(0, (pageWidth - page.column) / 2) + pageGap(pageWidth) }
    /// The panel over the window, if one is open.
    var sheet: SidePanel?

    func takeDetail() -> String? {
        defer { detail = nil }
        return detail
    }
}

/// A page's title and the line under it, with its buttons at the right.
struct PageHead<Actions: View>: View {
    let title: String
    var about = ""
    @ViewBuilder var actions: Actions

    var body: some View {
        HStack(alignment: .bottom, spacing: 16) {
            VStack(alignment: .leading, spacing: 5) {
                Text(title).font(.round(26, .bold)).kerning(-0.2).accessibilityAddTraits(.isHeader)
                if !about.isEmpty {
                    Text(about).foregroundStyle(Palette.ink2).lineSpacing(2.5).frame(maxWidth: 510, alignment: .leading)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            HStack(spacing: 8) { actions }
        }
    }
}

extension PageHead where Actions == EmptyView {
    init(title: String, about: String = "") { self.init(title: title, about: about) { EmptyView() } }
}

/// A page that scrolls: a centred column. `content` gets the width of the whole page, to choose how many columns it
/// has.
struct PageScroll<Content: View>: View {
    let page: Page
    @ViewBuilder let content: (CGFloat) -> Content
    @ViewState private var width: CGFloat = 900

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 22) { content(width) }
                .padding(EdgeInsets(top: 8, leading: pageGap(width), bottom: 64, trailing: pageGap(width)))
                .frame(maxWidth: page.column, alignment: .leading)
                .frame(maxWidth: .infinity)
        }
        .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { width = $0 }
    }

}

extension View {
    /// Under something that floats at the end of a page: the page's words fade out before they reach it.
    func overFade() -> some View {
        background(alignment: .bottom) {
            LinearGradient(colors: [Palette.bg.opacity(0), Palette.bg], startPoint: .top, endPoint: .center)
                .padding(.top, -26).ignoresSafeArea().allowsHitTesting(false)
        }
    }
}

/// The room left and right of a page: less in a small window.
func pageGap(_ width: CGFloat) -> CGFloat { width < 560 ? 20 : width < 820 ? 28 : 40 }

/// Nothing to show yet, in a quiet line.
struct EmptyBox: View {
    let text: String
    init(_ text: String) { self.text = text }

    var body: some View {
        Text(text).foregroundStyle(Palette.ink3).multilineTextAlignment(.center)
            .frame(maxWidth: .infinity).padding(16)
            .background(Palette.fill, in: .rect(cornerRadius: 12, style: .continuous))
    }
}

/// A page with nothing in it yet: the mascot asleep, and what will show up here.
struct EmptyPage: View {
    let text: String
    init(_ text: String) { self.text = text }

    var body: some View {
        VStack(spacing: 16) {
            Mascot(mood: .sleeping, size: 72)
            Text(text).foregroundStyle(Palette.ink2).multilineTextAlignment(.center).lineSpacing(2.5).frame(maxWidth: 340)
        }
        .frame(maxWidth: .infinity, minHeight: 280)
        .accessibilityElement(children: .combine)
    }
}

/// The title of a column, with how many things are in it.
struct ColumnHead<Trailing: View>: View {
    let title: String
    var count = 0
    var dot: Color?
    @ViewBuilder var trailing: Trailing

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            HStack(spacing: 7) {
                if let dot { Dot(colour: dot, size: 8) }
                Text(title).font(.round(15)).accessibilityAddTraits(.isHeader)
            }
            if count > 0 { Text("\(count)").font(.body(12.5)).foregroundStyle(Palette.ink3) }
            Spacer(minLength: 0)
            trailing
        }
        .padding(EdgeInsets(top: 4, leading: 2, bottom: 0, trailing: 2))
    }
}

extension ColumnHead where Trailing == EmptyView {
    init(title: String, count: Int = 0, dot: Color? = nil) { self.init(title: title, count: count, dot: dot) { EmptyView() } }
}
