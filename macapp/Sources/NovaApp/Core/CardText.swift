import Foundation
import NaturalLanguage

/// An answer laid out for a glance: the first sentence strong, the rest below it. Made for text that is still
/// arriving: a word shows once it is whole, and the split between the two parts never moves after it is made, so
/// nothing already on screen changes place.
nonisolated struct CardText: Equatable, Sendable {
    var lead = ""
    var rest: [Prose.Block] = []
    var isRightToLeft = false
    /// Where the first sentence ended, in characters; kept from one update to the next.
    private var split: Int?
    private var source = ""

    var isEmpty: Bool { lead.isEmpty && rest.isEmpty }

    /// `isWhole` is false while more text may come.
    mutating func take(_ text: String, isWhole: Bool) {
        let shown = isWhole ? text.trimmingCharacters(in: .whitespacesAndNewlines) : Self.wholeWords(text)
        guard shown != source || (isWhole && split == nil) else { return }
        if !shown.hasPrefix(source.prefix(split ?? source.count)) { split = nil }
        source = shown
        if split == nil { split = Self.leadEnd(shown) }
        let cut = split ?? shown.count
        lead = cut == 0 ? "" : String(shown.prefix(cut)).trimmingCharacters(in: .whitespacesAndNewlines)
        let tail = String(shown.dropFirst(cut)).trimmingCharacters(in: .whitespacesAndNewlines)
        rest = tail.isEmpty ? [] : Prose.markdown(tail, keepsLines: true)
        isRightToLeft = Direction.isRightToLeft(shown) ?? false
    }

    /// About how many words, also where words have no spaces between them.
    var wordCount: Int { source.count / 5 }
    var leadWordCount: Int { lead.count / 5 }

    static func whole(_ text: String) -> CardText {
        var out = CardText()
        out.take(text, isWhole: true)
        return out
    }

    /// Without the last, perhaps unfinished word: half a word would jump to the next line when it grows.
    /// Scripts written without spaces have no such word, so nothing is held back there.
    static func wholeWords(_ text: String) -> String {
        guard let last = text.last, !last.isWhitespace, Direction.usesSpaces(text.suffix(24)) else { return text }
        guard let space = text.lastIndex(where: \.isWhitespace) else { return "" }
        return String(text[...space])
    }

    /// The end of the first sentence, once something follows it. 0 when the text opens with a list or a heading;
    /// nil while the first sentence is still being written.
    private static func leadEnd(_ text: String) -> Int? {
        let body = text.drop(while: \.isWhitespace)
        if body.starts(with: /([-*\u{2022}]|\d+[.)]|#{1,6}|```)\s/) { return 0 }
        let firstLine = body.prefix { $0 != "\n" }
        let skipped = text.count - body.count
        let tokens = NLTokenizer(unit: .sentence)
        tokens.string = String(firstLine)
        let first = tokens.tokenRange(at: tokens.string!.startIndex)
        let sentence = tokens.string![first]
        if sentence.count < firstLine.count { return skipped + sentence.count }
        return firstLine.count < body.count ? skipped + firstLine.count : nil
    }
}

nonisolated enum Direction {
    /// The direction of the first letter that has one; nil for text without letters.
    static func isRightToLeft(_ text: some StringProtocol) -> Bool? {
        for scalar in text.unicodeScalars where scalar.properties.isAlphabetic { return isRightToLeft(scalar) }
        return nil
    }

    private static func isRightToLeft(_ scalar: Unicode.Scalar) -> Bool {
        switch scalar.value {
        case 0x0590...0x08FF, 0xFB1D...0xFDFF, 0xFE70...0xFEFF, 0x10800...0x10FFF, 0x1E800...0x1EFFF: true
        default: false
        }
    }

    /// False for text in a script that is written without spaces between words.
    static func usesSpaces(_ text: some StringProtocol) -> Bool {
        !text.unicodeScalars.contains { scalar in
            switch scalar.value {
            case 0x0E00...0x0EFF, 0x1000...0x109F, 0x1780...0x17FF, 0x3000...0x30FF, 0x3400...0x4DBF,
                 0x4E00...0x9FFF, 0xF900...0xFAFF, 0xFF00...0xFFEF, 0x20000...0x3134F: true
            default: false
            }
        }
    }
}
