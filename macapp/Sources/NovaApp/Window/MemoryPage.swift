import SwiftUI

struct MemoryPage: View {
    let model: AppModel

    var body: some View {
        Loading(model: model, areas: ["memory"]) { api in
            try await api.get("memory") as MemoryReply
        } content: { reply in
            PageScroll(page: .memory) { width in
                PageHead(title: "Memory", about: "What Nova remembers between conversations. Each part has a size limit, "
                         + "so Nova merges older notes as it learns more. Edit anything that is wrong.")
                let columns = width >= 1500 ? 4 : width >= 800 ? 2 : 1
                Grid(alignment: .topLeading, horizontalSpacing: 20, verticalSpacing: 20) {
                    ForEach(Array(stride(from: 0, to: reply.sections.count, by: columns)), id: \.self) { start in
                        GridRow {
                            ForEach(reply.sections[start..<min(start + columns, reply.sections.count)]) {
                                MemoryCard(model: model, part: $0)
                            }
                        }
                    }
                }
            }
        }
    }
}

private struct MemoryCard: View {
    let model: AppModel
    let part: MemoryPart
    @ViewState private var draft: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                Text(part.label).font(.round(16)).accessibilityAddTraits(.isHeader)
                Spacer(minLength: 0)
                meter
            }
            if !part.hint.isEmpty {
                Text(part.hint).font(.body(12.5)).foregroundStyle(Palette.ink3).padding(.top, 2).padding(.bottom, 12)
            }
            if part.entries.isEmpty {
                Text("Nothing here yet.").font(.body(13)).foregroundStyle(Palette.ink3)
                    .frame(maxWidth: .infinity).padding(.vertical, 22)
            }
            ForEach(part.entries, id: \.self) { entry in
                MemoryRow(text: entry,
                          save: { await act(["action": "replace", "old": .string(entry), "new": .string($0)], done: "Updated") },
                          remove: { await act(["action": "remove", "old": .string(entry)], done: "Removed") })
            }
            Spacer(minLength: 6)
            if draft != nil {
                NoteEditor(text: Binding(get: { draft ?? "" }, set: { draft = $0 }), prompt: "Something Nova should remember",
                           cancel: { draft = nil }) {
                    if await act(["action": "add", "entry": .string(draft ?? "")], done: "Saved") { draft = nil }
                }
                .padding(.bottom, 6)
            } else {
                Button { draft = "" } label: { Label { Text("Add a note") } icon: { IconView(.plus, size: 14) } }
                    .buttonStyle(.nova(.quiet)).padding(.leading, -9)
            }
        }
        .padding(EdgeInsets(top: 18, leading: 18, bottom: 12, trailing: 18))
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .card()
    }

    private var meter: some View {
        let percent = Int((part.fullness * 100).rounded())
        return HStack(spacing: 8) {
            Capsule().fill(Palette.fill2).frame(width: 56, height: 4)
                .overlay(alignment: .leading) {
                    Capsule().fill(percent >= 85 ? Palette.star : Palette.accent).frame(width: max(4, 56 * part.fullness))
                }
            Text("\(percent)% full").font(.body(11.5)).foregroundStyle(Palette.ink3).monospacedDigit()
        }
        .help("\(part.chars.formatted()) of \(part.limit.formatted()) characters")
        .accessibilityElement(children: .combine)
    }

    private func act(_ body: JSONValue, done: String) async -> Bool {
        await model.change("POST", "memory/\(part.key)", body, done: done)?.ok == true
    }
}

private struct MemoryRow: View {
    let text: String
    let save: (String) async -> Bool
    let remove: () async -> Bool
    @ViewState private var draft: String?
    @ViewState private var isHovered = false
    @ViewState private var isRemoving = false

    var body: some View {
        Group {
            if draft != nil {
                NoteEditor(text: Binding(get: { draft ?? "" }, set: { draft = $0 }), prompt: "Edit note", cancel: { draft = nil }) {
                    if draft == text { draft = nil } else if await save(draft ?? "") { draft = nil }
                }
                .padding(.vertical, 6)
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 9) {
                    Dot(colour: Palette.ink3.opacity(0.6), size: 4).alignmentGuide(.firstTextBaseline) { $0[.bottom] + 3 }
                    VStack(alignment: .leading, spacing: 6) {
                        Text(text).lineSpacing(3.5).textSelection(.enabled)
                        if isRemoving { question }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .padding(.horizontal, 8).padding(.vertical, 7)
                .background(isHovered ? Palette.fill : .clear, in: .rect(cornerRadius: 8))
                .overlay(alignment: .topTrailing) { if isHovered, !isRemoving { actions } }
                .onHover { isHovered = $0 }
                .contextMenu {
                    Button("Edit") { draft = text }
                    Button("Remove\u{2026}", role: .destructive) { isRemoving = true }
                }
                .accessibilityElement(children: isRemoving ? .contain : .combine)
                .accessibilityAction(named: "Edit") { draft = text }
                .accessibilityAction(named: "Remove") { isRemoving = true }
            }
        }
        .padding(.horizontal, -8)
    }

    private var actions: some View {
        HStack(spacing: 2) {
            Button("Edit") { draft = text }.buttonStyle(.nova(.quiet, isSmall: true))
            Button("Remove") { isRemoving = true }.buttonStyle(.nova(.quiet, isSmall: true))
        }
        .background(Palette.fill, in: .rect(cornerRadius: 7)).padding(5)
    }

    private var question: some View {
        HStack(spacing: 6) {
            Text("Remove this note?").font(.body(12.5)).foregroundStyle(Palette.ink2)
            Button("Remove") { Task { _ = await remove() } }.buttonStyle(.nova(.danger, isSmall: true))
            Button("Keep") { isRemoving = false }.buttonStyle(.nova(.plain, isSmall: true))
        }
    }
}

/// Edit in place: Return saves, Escape cancels.
private struct NoteEditor: View {
    @Binding var text: String
    let prompt: String
    let cancel: () -> Void
    let save: () async -> Void
    @FocusState private var isFocused: Bool
    private var isBlank: Bool { text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }

    var body: some View {
        VStack(alignment: .trailing, spacing: 8) {
            TextField(prompt, text: $text, prompt: Text(prompt).foregroundStyle(Palette.ink3), axis: .vertical)
                .textFieldStyle(.plain).lineSpacing(3).lineLimit(2...8)
                .padding(.horizontal, 10).padding(.vertical, 8).fieldFace(isFocused: isFocused)
                .focused($isFocused)
                .onSubmit { if !isBlank { Task { await save() } } }
            HStack(spacing: 6) {
                Button("Cancel", action: cancel).buttonStyle(.nova)
                Button("Save") { Task { await save() } }.buttonStyle(.nova(.primary)).disabled(isBlank)
            }
        }
        .onAppear { isFocused = true }
        .onExitCommand(perform: cancel)
    }
}
