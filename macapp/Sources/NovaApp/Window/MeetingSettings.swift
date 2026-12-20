import SwiftUI

/// Everything about meetings in one place: the engine's own settings in a sensible order, the space used, and the
/// way to remove it all. A setting this app does not know yet comes last, so none is ever missing.
struct MeetingSettings: View {
    let model: AppModel
    let items: [Prefs.Item]
    let microphones: [String]
    @ViewState private var size: MeetingsReply.Size?
    @ViewState private var isDeleting = false

    static func items(_ prefs: Prefs) -> [Prefs.Item] {
        prefs.groups.flatMap(\.items).filter { $0.key.hasPrefix("meetings.") || $0.key.hasPrefix("hotkeys.meeting_") }
    }

    /// The brief and the help in a call first, then the keys, the notes, what is kept, and which calls.
    private static let order = [
        "enabled", "brief", "brief_minutes", "assist", "auto_help", "cards", "length", "look_up", "web_search", "screen", "read_shared_screen", "code_agent", "about_me",
        "speak", "meeting_say", "meeting_catch_up", "meeting_panel", "notes", "remember", "max_cost_usd", "my_words", "store",
        "keep_transcript_days", "hide_when_sharing", "apps", "ignore_apps",
    ]

    var body: some View {
        TitledGroup(title: "Meetings", remark: "Sound is never saved. Tasks you added from a meeting stay.") {
            ForEach(ordered) { PrefRow(model: model, item: $0, microphones: microphones) }
            Row(title: "All meetings", help: used) {
                Button("Delete all meetings\u{2026}") { isDeleting = true }.buttonStyle(.nova(.danger)).disabled((size?.meetings ?? 0) == 0)
            }
        }
        .task(id: model.revision(of: ["meetings"])) {
            let reply: MeetingsReply? = try? await model.api.get("meetings", ["limit": "1"])
            size = reply?.size
        }
        .confirmationDialog("Delete all meetings?", isPresented: $isDeleting) {
            Button("Delete All Meetings", role: .destructive) {
                Task { await model.change("DELETE", "meetings", ["confirm": true], done: "All meetings are deleted") }
            }
        } message: { Text("All notes, transcripts and answers are removed for good.") }
    }

    private var ordered: [Prefs.Item] {
        Self.order.compactMap { key in items.first { Self.name($0) == key } } + items.filter { !Self.order.contains(Self.name($0)) }
    }

    private static func name(_ item: Prefs.Item) -> String { String(item.key.drop { $0 != "." }.dropFirst()) }

    private var used: String {
        guard let size else { return "Nothing kept yet" }
        return "\(size.meetings == 1 ? "1 meeting" : "\(size.meetings) meetings"), \(Say.size(bytes: size.bytes))"
    }
}
