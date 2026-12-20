import Foundation
import Observation

/// What the user is doing with the meeting window.
@Observable
final class MeetingState {
    enum Tab: String, CaseIterable { case help = "Help", transcript = "Transcript", notes = "My notes" }

    var isOpen = true
    var tab = Tab.help
    var isHovered = false
    var atRight = true
    var atBottom = false
    /// The offer hangs under the mascot, or stands over it.
    var isOfferBelow = true
    var width: CGFloat = 400
    var maxHeight: CGFloat = 560
    var textScale: CGFloat = 1
    /// The card a typed question continues.
    var continues: LiveCard?
    /// The transcript line to show, from a time chip.
    var line: Ref?
    /// A new card, shown on the pill for a moment.
    var peek: LiveCard?
    /// Development: draws this card as under the pointer, for pictures.
    var pointed: Ref?
    /// Cards that came while nobody looked.
    var unseen: Set<Ref> = []

    func open(_ tab: Tab? = nil) {
        if let tab { self.tab = tab }
        isOpen = true
        peek = nil
    }

    func show(line: Ref) {
        self.line = line
        open(.transcript)
    }
}

/// What the meeting views can ask of the window around them.
struct MeetingWindowActions {
    var setOpen: (Bool) -> Void = { _ in }
    var hide: () -> Void = {}
    var setTextScale: (CGFloat) -> Void = { _ in }
    var releaseKeyboard: () -> Void = {}
    var dragWidth: (_ width: CGFloat, _ isOver: Bool) -> Void = { _, _ in }
    var dragHeight: (_ height: CGFloat, _ isOver: Bool) -> Void = { _, _ in }
    var openNotes: (Ref) -> Void = { _ in }
    /// An earlier meeting an answer rests on; the window stays.
    var openMeeting: (Ref) -> Void = { _ in }
    var openLink: (URL) -> Void = { _ in }
}

/// When the list of cards moves by itself, and where to. The words being read never move.
nonisolated enum Follow {
    /// Where the list should stand while the newest card grows: at the end, but never so far that the first
    /// sentence of that card leaves the view.
    static func offset(content: CGFloat, viewport: CGFloat, newestTop: CGFloat?) -> CGFloat {
        let end = max(0, content - viewport)
        return newestTop.map { min(end, max(0, $0)) } ?? end
    }

    /// Does a new card take the view? One the user asked for always does. One that came by itself does not while
    /// the user reads: the pointer is on the window, the list is not at its end, or the last answer is too fresh.
    static func takes(isAsked: Bool, isAtEnd: Bool, isHovered: Bool, lastAnswer: (words: Int, age: TimeInterval)?) -> Bool {
        if isAsked { return true }
        guard isAtEnd, !isHovered else { return false }
        guard let lastAnswer else { return true }
        return lastAnswer.age > readingTime(words: lastAnswer.words)
    }

    /// Reading while talking is slow: about two words a second, after finding the place.
    static func readingTime(words: Int) -> TimeInterval { min(40, 4 + Double(words) / 2) }
}
