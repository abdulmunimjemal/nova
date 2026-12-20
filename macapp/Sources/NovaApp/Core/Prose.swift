import Foundation

/// Plain text with light structure (the morning brief, a skill's steps), split into blocks to lay out.
nonisolated enum Prose {
    enum Block: Equatable {
        case heading(String)
        case paragraph(String)
        case item(marker: String, text: String)
        case code(String)
    }

    /// The brief: short lines followed by a list are headings; "- " starts an item.
    static func brief(_ text: String) -> [Block] {
        let lines = text.components(separatedBy: "\n").map { $0.trimmingCharacters(in: .whitespaces) }
        return lines.enumerated().compactMap { index, line in
            if line.isEmpty { return nil }
            if let item = bullet(line) { return .item(marker: "\u{2022}", text: item) }
            let next = lines.dropFirst(index + 1).first ?? ""
            if bullet(next) != nil, line.count < 48, !".!?".contains(line.last!) {
                return .heading(line.hasSuffix(":") ? String(line.dropLast()) : line)
            }
            return .paragraph(line)
        }
    }

    /// A skill: front matter dropped, then headings, lists, code and paragraphs. `keepsLines` makes every line its
    /// own paragraph, for text that was not wrapped by hand.
    static func markdown(_ text: String, keepsLines: Bool = false) -> [Block] {
        var lines = text.components(separatedBy: "\n")
        if lines.first == "---", let end = lines.dropFirst().firstIndex(of: "---") { lines.removeSubrange(...end) }
        var blocks: [Block] = [], paragraph: [String] = [], code: [String]?
        func flush() {
            if !paragraph.isEmpty { blocks.append(.paragraph(paragraph.joined(separator: " "))) }
            paragraph = []
        }
        for line in lines {
            let bare = line.trimmingCharacters(in: .whitespaces)
            if bare.hasPrefix("```") {
                if let open = code { blocks.append(.code(open.joined(separator: "\n"))); code = nil }
                else { flush(); code = [] }
            } else if code != nil {
                code?.append(line)
            } else if bare.isEmpty {
                flush()
            } else if let heading = bare.wholeMatch(of: /#{1,6}\s+(.*)/) {
                flush(); blocks.append(.heading(String(heading.1)))
            } else if let item = bullet(bare) {
                flush(); blocks.append(.item(marker: "\u{2022}", text: item))
            } else if let item = bare.wholeMatch(of: /(\d+)[.)]\s+(.*)/) {
                flush(); blocks.append(.item(marker: "\(item.1).", text: String(item.2)))
            } else {
                paragraph.append(bare)
                if keepsLines { flush() }
            }
        }
        flush()
        if let code { blocks.append(.code(code.joined(separator: "\n"))) }
        return blocks
    }

    private static func bullet(_ line: String) -> String? {
        line.wholeMatch(of: /[-*\u{2022}]\s+(.*)/).map { String($0.1) }
    }

    /// Bold, italics and code inside a line.
    static func inline(_ text: String) -> AttributedString {
        (try? AttributedString(markdown: text, options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace)))
            ?? AttributedString(text)
    }

    /// Search snippets mark matches with [brackets]; plain snippets have the words highlighted here.
    static func snippet(_ text: String, query: String) -> AttributedString {
        var out = AttributedString()
        let marks = text.matches(of: /\[([^\]]+)\]/)
        guard marks.isEmpty else {
            var at = text.startIndex
            for mark in marks {
                out += AttributedString(String(text[at..<mark.range.lowerBound]))
                out += strong(String(mark.1))
                at = mark.range.upperBound
            }
            return out + AttributedString(String(text[at...]))
        }
        out = AttributedString(text)
        for word in query.split(separator: " ") where word.count > 1 {
            if let range = out.range(of: String(word), options: [.caseInsensitive, .diacriticInsensitive]) {
                out[range].inlinePresentationIntent = .stronglyEmphasized
            }
        }
        return out
    }

    private static func strong(_ text: String) -> AttributedString {
        var out = AttributedString(text)
        out.inlinePresentationIntent = .stronglyEmphasized
        return out
    }
}
