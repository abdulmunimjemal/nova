import SwiftUI

/// The earlier states of one meeting's notes. Going back to one makes a copy of it the newest, so nothing is lost.
struct NotesVersions: View {
    let model: AppModel
    /// The meeting's address, "meetings/7".
    let path: String
    let newest: Int
    let done: () -> Void
    @ViewState var chosen: Int?
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        Loading(model: model, areas: []) { [path] api in
            try await api.get("\(path)/notes") as NotesVersionsReply
        } content: { reply in
            ScrollView {
                RowGroup {
                    ForEach(reply.versions) { version in
                        VStack(alignment: .leading, spacing: 12) {
                            row(version)
                            if chosen == version.version {
                                VersionText(model: model, path: "\(path)/notes/\(version.version)")
                                if version.version != newest {
                                    Button("Use this version") { restore(version) }.buttonStyle(.nova(.primary))
                                }
                            }
                        }
                        .padding(.horizontal, 16).padding(.vertical, 12)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
                .padding(20)
            }
        }
    }

    private func row(_ version: MeetingReply.Version) -> some View {
        Button {
            withAnimation(reduceMotion ? nil : .smooth(duration: 0.2)) { chosen = chosen == version.version ? nil : version.version }
        } label: {
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                VStack(alignment: .leading, spacing: 3) {
                    Text("Version \(version.version)").font(.body(13.5, .semibold))
                    Text(about(version)).font(.body(12)).foregroundStyle(Palette.ink3).multilineTextAlignment(.leading)
                }
                Spacer(minLength: 8)
                if version.version == newest { Chip("Newest", .nova) }
                Image(systemName: "chevron.right").font(.system(size: 10, weight: .semibold)).foregroundStyle(Palette.ink3)
                    .rotationEffect(.degrees(chosen == version.version ? 90 : 0))
            }
            .contentShape(.rect)
        }
        .buttonStyle(.plain)
        .accessibilityValue(chosen == version.version ? "Open" : "Closed")
    }

    private func about(_ version: MeetingReply.Version) -> String {
        let asked = version.instruction.flatMap { $0.isEmpty ? nil : "asked for: \($0)" }
        return [version.writtenBy == "user" ? "Edited by you" : "Written by Nova", version.t.map(Say.moment), asked]
            .compactMap(\.self).joined(separator: " \u{00B7} ")
    }

    private func restore(_ version: MeetingReply.Version) {
        Task {
            if await model.change("POST", "\(path)/notes/\(version.version)/restore",
                                  done: "Version \(version.version) is the newest again")?.ok != false { done() }
        }
    }
}

/// The words of one version, only to read.
private struct VersionText: View {
    let model: AppModel
    let path: String

    var body: some View {
        Loading(model: model, areas: []) { [path] api in
            try await api.get(path) as NotesVersionReply
        } content: { reply in
            ProseView(blocks: reply.notes.body.map { NotesBody($0).blocks } ?? [], size: 13.5)
        }
        .frame(minHeight: 60)
    }
}
