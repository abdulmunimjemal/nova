import SwiftUI

/// A time like "08:30". Saved a moment after the last change, so stepping through hours is one save.
struct TimeField: View {
    let label: String
    let value: String
    let save: (String) -> Void
    @ViewState private var time = Date.now

    var body: some View {
        ClockPicker(label: label, time: $time)
            .fixedSize()
            .padding(.leading, 8).padding(.trailing, 3).frame(height: 27)
            .fieldFace(isFocused: false)
            .onAppear(perform: read)
            .onChange(of: value, read)
            .task(id: time) {
                try? await Task.sleep(for: .milliseconds(700))
                if !Task.isCancelled, Say.clock(time) != value, Say.clock(value) != nil { save(Say.clock(time)) }
            }
    }

    private func read() { time = Say.clock(value) ?? time }
}

/// The Mac's own time picker without its box, so it wears the same field as everything around it.
private struct ClockPicker: NSViewRepresentable {
    let label: String
    @Binding var time: Date

    func makeNSView(context: Context) -> NSDatePicker {
        let picker = NSDatePicker()
        picker.datePickerStyle = .textFieldAndStepper
        picker.datePickerElements = .hourMinute
        picker.isBezeled = false
        picker.isBordered = false
        picker.drawsBackground = false
        picker.textColor = NSColor(Palette.ink2)
        picker.font = .systemFont(ofSize: 13)
        picker.setAccessibilityLabel(label)
        picker.target = context.coordinator
        picker.action = #selector(Coordinator.changed)
        return picker
    }

    func updateNSView(_ picker: NSDatePicker, context: Context) {
        context.coordinator.time = $time
        if picker.dateValue != time { picker.dateValue = time }
    }

    func makeCoordinator() -> Coordinator { Coordinator(time: $time) }

    final class Coordinator: NSObject {
        var time: Binding<Date>
        init(time: Binding<Date>) { self.time = time }
        @objc func changed(_ picker: NSDatePicker) { time.wrappedValue = picker.dateValue }
    }
}

struct TimeRange: View {
    let label: String
    let from: String
    let to: String
    let save: (String, String) -> Void

    var body: some View {
        HStack(spacing: 6) {
            TimeField(label: "\(label) from", value: from) { save($0, to) }
            Text("to")
            TimeField(label: "\(label) to", value: to) { save(from, $0) }
        }
    }
}

/// Text saved on Return or when the field is left; Escape puts the old value back.
struct SavedText: View {
    let label: String
    let value: String
    var isLong = false
    var allowsEmpty = true
    let save: (String) -> Void
    @ViewState private var text = ""
    @FocusState private var isFocused: Bool

    var body: some View {
        TextField(label, text: $text, axis: isLong ? .vertical : .horizontal)
            .textFieldStyle(.plain)
            .foregroundStyle(Palette.ink)
            .lineSpacing(isLong ? 3 : 0)
            .lineLimit(isLong ? 2...6 : 1...1)
            .padding(.horizontal, 10).padding(.vertical, isLong ? 8 : 6)
            .fieldFace(isFocused: isFocused)
            .frame(width: isLong ? nil : 260)
            .focused($isFocused)
            .onAppear { text = value }
            .onChange(of: value) { if !isFocused { text = value } }
            .onChange(of: isFocused) { if !isFocused { commit() } }
            .onSubmit(commit)
            .onExitCommand { text = value }
            .accessibilityLabel(label)
    }

    private func commit() {
        let clean = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if clean.isEmpty, !allowsEmpty { text = value } else if clean != value { save(clean) }
    }
}

/// A switch that moves at once and goes back when the change is refused.
struct SavedToggle: View {
    let label: String
    var help = ""
    let value: Bool
    let save: (Bool) async -> Bool
    @ViewState private var shown: Bool?

    var body: some View {
        Toggle(isOn: Binding(get: { shown ?? value }, set: { next in
            shown = next
            Task {
                _ = await save(next)
                shown = nil
            }
        })) {
            RowLabel(title: label, help: help)
        }
        .toggleStyle(.nova)
        .modifier(RowSpace())
    }
}
