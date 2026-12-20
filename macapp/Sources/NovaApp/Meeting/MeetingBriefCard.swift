import SwiftUI

/// A few minutes before a meeting, beside the mascot: what it is about, where it was left and what to have ready. It says
/// nothing aloud, takes no keyboard, and goes by itself once the meeting runs.
struct MeetingBriefCard: View {
    let brief: MeetingBrief
    /// As in OfferView.
    var isBelowMascot = true
    var actions = BriefActions()
    var close: () -> Void = {}
    var onFrame: (CGRect) -> Void = { _ in }
    @ViewState private var height: CGFloat = 0

    static let size = CGSize(width: 500, height: 600)

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .top, spacing: 12) {
                NovaFace(size: 34).padding(.top, 1)
                VStack(alignment: .leading, spacing: 1) {
                    Text(brief.name).font(.round(15)).foregroundStyle(Palette.ink).lineLimit(2).directed(by: brief.name)
                    BriefTime(brief: brief).font(.body(12.5)).foregroundStyle(Palette.ink2)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .accessibilityElement(children: .combine)
                if let url = brief.joins { Button("Join") { actions.open(url) }.buttonStyle(AccentPill()).font(.body(13)) }
                SymbolButton("Close the brief", "xmark", action: close)
            }
            ScrollView {
                BriefText(brief: brief, actions: actions)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { height = $0 }
            }
            .scrollBounceBehavior(.basedOnSize)
            .frame(height: min(max(16, height), 470))
        }
        .padding(EdgeInsets(top: 14, leading: 16, bottom: 16, trailing: 12))
        .frame(width: 460)
        .meetingGlass(corner: 24)
        .onGeometryChange(for: CGRect.self) { $0.frame(in: .global) } action: { onFrame($0) }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: isBelowMascot ? .top : .bottom)
        .padding(.vertical, 14)                  // room for the glass's shadow
        .environment(\.appearsActive, true)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Brief for \(brief.name)")
    }
}

/// Where the things in a brief lead.
struct BriefActions {
    var open: (URL) -> Void = { _ in }
    var openMeeting: (Ref) -> Void = { _ in }
}

/// "In 5 minutes", counting down, and who comes.
private struct BriefTime: View {
    let brief: MeetingBrief

    var body: some View {
        TimelineView(.periodic(from: .now, by: 20)) { context in
            Text([brief.starts.map { Say.until($0, now: context.date) }, brief.guests].compactMap(\.self).filter { !$0.isEmpty }
                .joined(separator: " \u{00B7} ")).lineLimit(2)
        }
    }
}

/// What stands in a brief, on the card and on the meeting's page.
struct BriefText: View {
    let brief: MeetingBrief
    let actions: BriefActions

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let about = brief.about { row(about, font: .body(14, .medium)) }
            if let line = brief.line, !line.isEmpty { Text(line).foregroundStyle(Palette.ink2) }
            part("Still open", brief.open)
            part("Have ready", brief.ready)
            part("Where it was left", brief.left)
            part("Who is there", brief.who)
            ForEach(brief.missing ?? [], id: \.self) { line in
                Label(line, systemImage: "exclamationmark.circle").font(.body(12)).foregroundStyle(Palette.ink2)
            }
        }
        .font(.body(13)).lineSpacing(2).foregroundStyle(Palette.ink)
        .fixedSize(horizontal: false, vertical: true)
    }

    @ViewBuilder private func part(_ title: String, _ points: [MeetingBrief.Point]?) -> some View {
        if let points, !points.isEmpty {
            VStack(alignment: .leading, spacing: 5) {
                Text(title).font(.round(12.5)).foregroundStyle(Palette.accentInk).accessibilityAddTraits(.isHeader)
                ForEach(points, id: \.self) { row($0) }
            }
        }
    }

    private func row(_ point: MeetingBrief.Point, font: Font = .body(13)) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Group {
                if let name = point.name { Text("\(Text(name).fontWeight(.semibold))  \(point.text)") } else { Text(point.text) }
            }
            .font(font).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
            HStack(spacing: 2) {
                ForEach(brief.sources(of: point), id: \.n) { SourceMark(source: $0, actions: actions) }
            }
        }
        .directed(by: point.text)
        .accessibilityElement(children: .contain)
    }
}

/// What a point rests on: its kind as a small sign, its name as help, and a press opens it.
private struct SourceMark: View {
    let source: MeetingBrief.Source
    let actions: BriefActions
    @ViewState private var isHovered = false

    var body: some View {
        let leads = source.meetingId != nil || url != nil
        Button {
            if let id = source.meetingId { actions.openMeeting(id) } else if let url { actions.open(url) }
        } label: {
            Image(systemName: symbol).font(.system(size: 10.5, weight: .medium))
                .foregroundStyle(isHovered && leads ? Palette.accentInk : Palette.ink2)
                .frame(width: 20, height: 18)
                .background(isHovered && leads ? Palette.accentSoft2 : Palette.badge, in: .capsule)
                .contentShape(.capsule)
        }
        .buttonStyle(.plain)
        .allowsHitTesting(leads)
        .onHover { isHovered = $0 }
        .help(name)
        .accessibilityLabel("From \(name)")
    }

    private var url: URL? { source.link.flatMap { $0.isEmpty ? nil : URL(string: $0) } }
    private var name: String { [source.label, source.title].compactMap(\.self).filter { !$0.isEmpty }.joined(separator: ": ") }

    /// The engine names the kinds; one this app does not know is a page like any other.
    private var symbol: String {
        switch source.kind {
        case "event": "calendar"
        case "meeting": "waveform"
        case "mail": "envelope"
        case "page": "book.closed"
        case "files": "folder"
        case "slack": "bubble.left"
        default: "doc.text"
        }
    }
}
