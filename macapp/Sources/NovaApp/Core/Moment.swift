import Foundation

nonisolated enum Mood: String, Sendable, CaseIterable {
    case sleeping, waking, listening, thinking, speaking, acting, error

    var isLive: Bool { self != .sleeping && self != .error }
}

/// What is happening right now. Pure, so it is easy to test.
nonisolated struct Moment: Equatable, Sendable {
    var mood: Mood = .sleeping
    /// A problem that stays until it is solved.
    var alarm = ""
    var task: LiveTask?

    mutating func enter(_ next: Mood) {
        if next != .acting, next != .thinking, next != .speaking { task = nil }
        mood = next
    }

    var isWaitingForYes: Bool { mood == .acting && task?.current?.status == "waiting" }

    /// Stop is offered while there is something to stop.
    var canStop: Bool { mood == .thinking || mood == .acting || mood == .speaking }

    /// Beside the mascot in the window.
    var sentence: String {
        switch mood {
        case .sleeping: "Say \u{201C}Hey Nova\u{201D}"
        case .waking, .listening: "Listening"
        case .thinking: "Thinking"
        case .speaking: "Talking"
        case .acting: isWaitingForYes ? "Waiting for your yes" : "Working on your screen"
        case .error: "Something went wrong"
        }
    }

    /// In the menu bar box, where there is room for a word.
    var word: String {
        switch mood {
        case .sleeping: alarm.isEmpty ? "Ready" : "Problem"
        case .waking, .listening: "Listening"
        case .thinking: "Thinking"
        case .speaking: "Talking"
        case .acting: "Working"
        case .error: "Problem"
        }
    }
}
