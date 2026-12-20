import AppKit
import SwiftUI

/// Click, then press a combination, or press and release one modifier on its own. Escape cancels. The engine
/// decides whether the key can be used (novakit/voice/listen/hotkeys.py) and says why when it cannot.
struct ShortcutRecorder: View {
    let item: Prefs.Item
    let save: (JSONValue) -> Void
    @ViewState private var isRecording = false
    @ViewState private var recorder = KeyRecorder()

    var body: some View {
        Button(isRecording ? "Press the key\u{2026}" : (item.display ?? "").isEmpty ? "None" : item.display!) {
            isRecording ? stop() : start()
        }
        .buttonStyle(.nova(isRecording ? .primary : .plain))
        .accessibilityLabel("\(item.title): \(item.display ?? "none")")
        .accessibilityHint("Records a new shortcut")
        .onDisappear(perform: stop)
    }

    private func start() {
        isRecording = true
        recorder.start { event in
            stop()
            if let event { save(event) }
        }
    }

    private func stop() {
        recorder.stop()
        isRecording = false
    }
}

/// Reads keys sent to this app only, and describes them the way the engine's recorder expects.
final class KeyRecorder {
    private var monitor: Any?
    private var lone: UInt16?
    private var sawOther = false

    func start(_ done: @escaping (JSONValue?) -> Void) {
        stop()
        (lone, sawOther) = (nil, false)
        monitor = NSEvent.addLocalMonitorForEvents(matching: [.keyDown, .flagsChanged]) { [weak self] event in
            guard let self else { return event }
            if event.type == .keyDown {
                done(event.keyCode == 53 ? nil : Self.describe(event))
            } else if let name = Self.modifiers[event.keyCode] {
                let held = !event.modifierFlags.isDisjoint(with: [.command, .option, .control, .shift])
                if held { if lone == nil, !sawOther { lone = event.keyCode } else { sawOther = true } }
                else if lone == event.keyCode, !sawOther { done(["code": .string(name)]) }
                else { (lone, sawOther) = (nil, false) }
            }
            return nil
        }
    }

    func stop() {
        if let monitor { NSEvent.removeMonitor(monitor) }
        monitor = nil
    }

    static func describe(_ event: NSEvent) -> JSONValue? {
        guard let code = codes[event.keyCode] else { return ["code": "Unknown"] }
        let flags = event.modifierFlags
        return ["code": .string(code), "ctrlKey": .bool(flags.contains(.control)), "altKey": .bool(flags.contains(.option)),
                "shiftKey": .bool(flags.contains(.shift)), "metaKey": .bool(flags.contains(.command))]
    }

    static let modifiers: [UInt16: String] = [
        61: "AltRight", 54: "MetaRight", 62: "ControlRight", 58: "AltLeft", 55: "MetaLeft", 59: "ControlLeft",
        56: "ShiftLeft", 60: "ShiftRight",
    ]

    /// macOS key codes (positions, whatever the layout) to the names the engine knows.
    static let codes: [UInt16: String] = {
        var all: [UInt16: String] = [
            49: "Space", 36: "Enter", 76: "NumpadEnter", 48: "Tab", 51: "Backspace", 117: "Delete", 123: "ArrowLeft",
            124: "ArrowRight", 125: "ArrowDown", 126: "ArrowUp", 115: "Home", 119: "End", 116: "PageUp", 121: "PageDown",
            27: "Minus", 24: "Equal", 33: "BracketLeft", 30: "BracketRight", 42: "Backslash", 41: "Semicolon",
            39: "Quote", 43: "Comma", 47: "Period", 44: "Slash", 50: "Backquote",
        ]
        let letters: [(UInt16, String)] = [
            (0, "A"), (11, "B"), (8, "C"), (2, "D"), (14, "E"), (3, "F"), (5, "G"), (4, "H"), (34, "I"), (38, "J"),
            (40, "K"), (37, "L"), (46, "M"), (45, "N"), (31, "O"), (35, "P"), (12, "Q"), (15, "R"), (1, "S"),
            (17, "T"), (32, "U"), (9, "V"), (13, "W"), (7, "X"), (16, "Y"), (6, "Z")]
        for (code, letter) in letters { all[code] = "Key\(letter)" }
        for (digit, code) in [29, 18, 19, 20, 21, 23, 22, 26, 28, 25].enumerated() { all[UInt16(code)] = "Digit\(digit)" }
        for (index, code) in [122, 120, 99, 118, 96, 97, 98, 100, 101, 109, 103, 111, 105, 107, 113, 106, 64, 79, 80, 90]
            .enumerated() { all[UInt16(code)] = "F\(index + 1)" }
        return all
    }()
}
