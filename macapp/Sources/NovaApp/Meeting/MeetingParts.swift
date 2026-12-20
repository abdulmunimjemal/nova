import SwiftUI

/// The one thing to press, in Nova's colour. The system's prominent style turns grey in a window that is never active.
struct AccentPill: ButtonStyle {
    var isWide = false
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label.fontWeight(.semibold).foregroundStyle(Palette.onAccent)
            .padding(.horizontal, 14).padding(.vertical, 7)
            .frame(maxWidth: isWide ? .infinity : nil)
            .background(Palette.accent.opacity(configuration.isPressed ? 0.75 : isEnabled ? 1 : 0.5), in: .capsule)
            .contentShape(.capsule)
    }
}

/// The same shape, quiet: for the second choice beside it.
struct QuietPill: ButtonStyle {
    var isWide = false

    func makeBody(configuration: Configuration) -> some View {
        configuration.label.fontWeight(.medium).foregroundStyle(Palette.ink)
            .padding(.horizontal, 14).padding(.vertical, 7)
            .frame(maxWidth: isWide ? .infinity : nil)
            .background(Palette.surface.opacity(configuration.isPressed ? 0.95 : 0.6), in: .capsule)
            .overlay { Capsule().strokeBorder(Palette.line, lineWidth: 0.5) }
            .contentShape(.capsule)
    }
}

/// A small round button with only a symbol.
struct SymbolButton: View {
    let title: LocalizedStringKey
    let symbol: String
    let action: () -> Void
    @ViewState private var isHovered = false

    init(_ title: LocalizedStringKey, _ symbol: String, action: @escaping () -> Void) {
        (self.title, self.symbol, self.action) = (title, symbol, action)
    }

    var body: some View {
        Button(action: action) {
            Image(systemName: symbol).font(.system(size: 12, weight: .medium))
                .foregroundStyle(isHovered ? Palette.ink : Palette.ink2)
                .frame(width: 26, height: 26)
                .background(isHovered ? Palette.hover : .clear, in: .circle)
                .contentShape(.circle)
        }
        .buttonStyle(.plain)
        .onHover { isHovered = $0 }
        .help(title)
        .accessibilityLabel(title)
    }
}

/// The text size of the meeting window: the system's own sizes, times what the user chose in its menu.
private nonisolated struct TextScaleKey: EnvironmentKey { static let defaultValue: CGFloat = 1 }

extension EnvironmentValues {
    nonisolated var textScale: CGFloat {
        get { self[TextScaleKey.self] }
        set { self[TextScaleKey.self] = newValue }
    }
}

private struct ScaledText: ViewModifier {
    let style: NSFont.TextStyle
    let weight: Font.Weight
    var design = Font.Design.default
    @Environment(\.textScale) private var scale

    func body(content: Content) -> some View {
        content.font(.system(size: (NSFont.preferredFont(forTextStyle: style).pointSize * scale).rounded(), weight: weight, design: design))
    }
}

/// Fades the text out where it scrolls under the edge of its view, so no line is cut in half.
private struct SoftEdges: ViewModifier {
    func body(content: Content) -> some View {
        content.mask {
            VStack(spacing: 0) {
                LinearGradient(colors: [.clear, .black], startPoint: .top, endPoint: .bottom).frame(height: 10)
                Color.black
                LinearGradient(colors: [.black, .clear], startPoint: .top, endPoint: .bottom).frame(height: 10)
            }
        }
    }
}

extension View {
    func text(_ style: NSFont.TextStyle, _ weight: Font.Weight = .regular) -> some View {
        modifier(ScaledText(style: style, weight: weight))
    }

    /// A title in Nova's rounded letters.
    func roundText(_ style: NSFont.TextStyle) -> some View { modifier(ScaledText(style: style, weight: .semibold, design: .rounded)) }

    func softEdges() -> some View { modifier(SoftEdges()) }

    /// The meeting windows' glass. A video moves under it, so it carries more of Nova's colour than a bar would: the
    /// words have to be readable in one glance over any picture.
    func meetingGlass(corner: CGFloat) -> some View {
        novaGlass(RoundedRectangle(cornerRadius: corner, style: .continuous), strength: 0.8)
    }

    /// What was asked, the time, who spoke: quieter than the answer, still easy to read on the glass.
    func quiet() -> some View { foregroundStyle(Palette.ink2) }
}

/// Something went wrong: the sign in Nova's red, the words as always.
struct Warning: LabelStyle {
    func makeBody(configuration: Configuration) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 7) {
            configuration.icon.foregroundStyle(Palette.danger)
            configuration.title
        }
    }
}

/// Two dots, the call and the user. A dot is full while that side is heard.
struct ChannelDots: View {
    let meeting: MeetingModel
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        TimelineView(.periodic(from: .now, by: 0.5)) { context in
            HStack(spacing: 4) {
                dot("them", Palette.accent, at: context.date)
                dot("me", Palette.ok, at: context.date)
            }
        }
        .accessibilityHidden(true)
        .help("Left: the call. Right: you.")
    }

    private func dot(_ side: String, _ colour: Color, at now: Date) -> some View {
        let isHeard = meeting.phase == .live && (meeting.heard[side].map { now.timeIntervalSince($0) < 1.6 } ?? false)
        let isOff = side == "me" && meeting.muted == true
        return Circle()
            .fill(isHeard && !isOff ? colour : Palette.ink.opacity(0.2))
            .frame(width: 7, height: 7)
            .scaleEffect(isHeard && !isOff && !reduceMotion ? 1.15 : 1)
            .animation(reduceMotion ? nil : .smooth(duration: 0.25), value: isHeard)
    }
}

/// How long the call has gone on.
struct MeetingTimer: View {
    let started: Double?

    var body: some View {
        if let started {
            TimelineView(.periodic(from: Say.date(started), by: 1)) { context in
                Text(Say.clock(seconds: context.date.timeIntervalSince1970 - started))
                    .monospacedDigit()
                    .contentTransition(.identity)
            }
            .accessibilityLabel("Time in the call")
        }
    }
}

/// A moment of the meeting, as time into the call. Opens the transcript there.
struct TimeChip: View {
    let text: String
    /// The moment is something shown, not something said.
    var isScreen = false
    let action: () -> Void
    @ViewState private var isHovered = false

    var body: some View {
        Button(action: action) {
            HStack(spacing: 4) {
                if isScreen { Text("On screen") }
                Text(text).monospacedDigit()
            }
            .text(.callout, .medium)
            .foregroundStyle(isHovered ? Palette.accentInk : Palette.ink2)
            .padding(.horizontal, 7).padding(.vertical, 2)
            .background(isHovered ? Palette.accentSoft2 : Palette.badge, in: .capsule)
            .contentShape(.capsule)
        }
        .buttonStyle(.plain)
        .onHover { isHovered = $0 }
        .help("Show this in the transcript")
        .accessibilityLabel("Transcript at \(text)")
    }
}

/// An answer, first sentence strong, then the detail. Runs right to left when its own words do.
struct AnswerText: View {
    let text: CardText
    var lead: NSFont.TextStyle = .title3
    var rest: NSFont.TextStyle = .body

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            if !text.lead.isEmpty {
                Text(Prose.inline(text.lead)).text(lead, .semibold).lineSpacing(1.5)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if !text.rest.isEmpty {
                VStack(alignment: .leading, spacing: 5) {
                    ForEach(Array(text.rest.enumerated()), id: \.offset) { _, block in row(block) }
                }
                .text(rest)
            }
        }
        .multilineTextAlignment(.leading)
        .textSelection(.enabled)
        .frame(maxWidth: .infinity, alignment: .leading)
        .environment(\.layoutDirection, text.isRightToLeft ? .rightToLeft : .leftToRight)
    }

    @ViewBuilder private func row(_ block: Prose.Block) -> some View {
        switch block {
        case .heading(let text):
            Text(Prose.inline(text)).fontWeight(.semibold).foregroundStyle(Palette.accentInk).padding(.top, 3)
                .accessibilityAddTraits(.isHeader)
        case .paragraph(let text):
            Text(Prose.inline(text)).lineSpacing(1.5).fixedSize(horizontal: false, vertical: true)
        case .item(let marker, let text):
            HStack(alignment: .firstTextBaseline, spacing: 7) {
                Text(marker).quiet().monospacedDigit()
                Text(Prose.inline(text)).lineSpacing(1.5).fixedSize(horizontal: false, vertical: true)
            }
            .accessibilityElement(children: .combine)
        case .code(let text):
            Text(text).font(.callout.monospaced()).padding(8)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Palette.hover, in: .rect(cornerRadius: 8))
                .environment(\.layoutDirection, .leftToRight)
        }
    }
}

extension View {
    /// Lays one piece of text out in the direction of its own words.
    func directed(by text: String) -> some View {
        environment(\.layoutDirection, Direction.isRightToLeft(text) == true ? .rightToLeft : .leftToRight)
    }
}

/// As tall as its content, up to a limit; from there on the content scrolls.
struct UpTo: Layout {
    let height: CGFloat

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        guard let view = subviews.first else { return .zero }
        let wanted = view.sizeThatFits(.init(width: proposal.width, height: nil))
        return wanted.height <= height ? wanted : view.sizeThatFits(.init(width: proposal.width, height: height))
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        subviews.first?.place(at: bounds.origin, proposal: .init(bounds.size))
    }
}
