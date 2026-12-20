import SwiftUI

/// The user's own notes. Return keeps the line with its time; they shape the notes written after the call.
struct NotesTab: View {
    let meeting: MeetingModel
    @ViewState private var text = ""
    @ViewState private var begun: Date?
    @FocusState private var isFocused: Bool

    var body: some View {
        VStack(spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(Array(meeting.marks.enumerated()), id: \.offset) { _, mark in
                        MarkRow(mark: mark)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, 16).padding(.vertical, 4)
            }
            .defaultScrollAnchor(.bottom).defaultScrollAnchor(.top, for: .alignment)
            .softEdges()
            .scrollIndicators(.never)
            .overlay {
                if meeting.marks.isEmpty {
                    Text("What you write here is kept word for word and shapes the notes after the call.")
                        .quiet().multilineTextAlignment(.center).padding(.horizontal, 32)
                }
            }
            TextField("Write a note", text: $text, prompt: Text("Write a note").foregroundStyle(Palette.ink2), axis: .vertical)
                .textFieldStyle(.plain).lineLimit(1...6).focused($isFocused)
                .onSubmit(keep)
                .directed(by: text)
                .padding(.horizontal, 12).padding(.vertical, 8)
                .fieldFace(isFocused: isFocused, radius: 17, fill: Palette.surface.opacity(0.6))
                .padding(12)
        }
        .onChange(of: text) { old, new in if old.isEmpty, !new.isEmpty { begun = .now } }
        .onChange(of: meeting.lostNote) { _, lost in
            if let lost, text.isEmpty { text = lost }
            meeting.lostNote = nil
        }
        // Switching tabs or ending the call must not lose a line that has no Return yet.
        .onDisappear(perform: keep)
    }

    private func keep() {
        meeting.note(text, at: begun ?? .now)
        (text, begun) = ("", nil)
    }
}

struct MarkRow: View {
    let mark: MeetingMark

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            if let t = mark.t {
                Text(Say.clock(seconds: t)).text(.subheadline).quiet().monospacedDigit()
                    .frame(minWidth: 34, alignment: .trailing)
            }
            Text(mark.text).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                .directed(by: mark.text)
        }
        .accessibilityElement(children: .combine)
    }
}
