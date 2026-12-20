import SwiftUI

/// Once per call, beside the mascot: shall Nova help? Nothing is heard or sent before a yes. When Nova cannot tell
/// whether this is a call it asks that, and remembers the answer.
struct OfferView: View {
    let meeting: MeetingModel
    /// The glass hangs from the top of its window, or stands at the bottom when the mascot is below it.
    var isBelowMascot = true
    var answer: (MeetingModel.Command) -> Void = { _ in }
    var onFrame: (CGRect) -> Void = { _ in }
    @ViewState private var isCopied = false

    static let size = CGSize(width: 600, height: 150)

    private var isSure: Bool { meeting.now.sure != false }

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            NovaFace(size: 34).padding(.top, 1)
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 12) {
                    VStack(alignment: .leading, spacing: 1) {
                        Text(title).font(.round(15)).foregroundStyle(Palette.ink).lineLimit(1).directed(by: title)
                        if !subtitle.isEmpty { Text(subtitle).font(.body(12.5)).foregroundStyle(Palette.ink2).lineLimit(1) }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .accessibilityElement(children: .combine)
                    HStack(spacing: 6) {
                        Button(isSure ? "Help me" : "Yes") { answer(.start) }.buttonStyle(AccentPill())
                        Button("Notes only") { answer(.notesOnly) }.buttonStyle(QuietPill())
                        if isSure { Button("Not now") { answer(.decline) }.buttonStyle(QuietPill()) }
                        else { Button("Not a call") { answer(.notACall) }.buttonStyle(QuietPill()) }
                    }
                    .font(.body(13)).fixedSize()
                }
                HStack(alignment: .firstTextBaseline, spacing: 10) {
                    Text(note).foregroundStyle(Palette.ink2).frame(maxWidth: .infinity, alignment: .leading)
                    if isSure, let sentence = meeting.now.consentText, !sentence.isEmpty {
                        Button(isCopied ? "Copied" : "Tell the others") { MeetingMenu.copy(sentence); isCopied = true }
                            .buttonStyle(LinkButton()).fixedSize()
                            .help("Copies a sentence for the call's chat: \u{201C}\(sentence)\u{201D}")
                    }
                }
                .font(.body(12))
            }
        }
        .padding(EdgeInsets(top: 14, leading: 16, bottom: 14, trailing: 16))
        .frame(width: 560)
        .meetingGlass(corner: 24)
        .onGeometryChange(for: CGRect.self) { $0.frame(in: .global) } action: { onFrame($0) }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: isBelowMascot ? .top : .bottom)
        .padding(.vertical, 14)                  // room for the glass's shadow
        .environment(\.appearsActive, true)
        .accessibilityElement(children: .contain)
        .accessibilityLabel(isSure ? "Nova can help in this call" : "Is this a call?")
    }

    private var note: String {
        if !isSure { return "Nova cannot tell, and will remember your answer." }
        return meeting.now.note.flatMap { $0.isEmpty ? nil : $0 }
            ?? "Transcribed on this Mac. Text and shared screens go to your model provider."
    }

    private var app: String { meeting.meeting?.app ?? "" }
    private var name: String { meeting.meeting?.title ?? "" }

    private var title: String {
        if !isSure { return "Is this a call?" }
        return name.isEmpty ? "Help in this call?" : name
    }

    private var subtitle: String {
        if app.isEmpty { return "" }
        return isSure && !name.isEmpty ? "Help in this call on \(app)?" : "On \(app)"
    }
}
