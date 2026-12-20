import Foundation

/// The notes of one meeting. They are kept as the engine sent them, so what this app does not know survives an edit.
nonisolated struct NotesBody: Equatable, Sendable {
    typealias Path = [JSONValue.Step]
    struct Point: Identifiable, Equatable, Sendable {
        var path: Path
        var text: String
        var lines: [Ref]
        var quote: String
        var id: Path { path }
    }
    struct Topic: Identifiable, Equatable, Sendable {
        var path: Path
        var title: String
        var points: [Point]
        var id: Path { path }
    }

    private(set) var raw: JSONValue
    init(_ raw: JSONValue) { self.raw = raw }

    var title: String { raw["title"]?.string ?? "" }
    var summaryLine: String { raw["summary_line"]?.string ?? "" }
    var summary: String { raw["summary"]?.string ?? "" }
    var decisions: [Point] { points(at: [.key("decisions")]) }
    var questions: [Point] { points(at: [.key("questions")]) }
    var stillOpen: [Point] { points(at: [.key("still_open")]) }
    var topics: [Topic] {
        (raw["topics"]?.array ?? []).enumerated().map { index, topic in
            let path: Path = [.key("topics"), .index(index)]
            return Topic(path: path + [.key("title")], title: topic["title"]?.string ?? "",
                         points: points(at: path + [.key("points")]))
        }
    }
    /// The user's notes, word for word.
    var mine: [MeetingMark] {
        (raw["my_notes"]?.array ?? []).compactMap { note in
            (note.string ?? note["text"]?.string).map { MeetingMark(id: nil, t: note["t"]?.number, text: $0) }
        }
    }

    private func points(at path: Path) -> [Point] {
        (raw[path]?.array ?? []).enumerated().compactMap { index, point in
            guard let text = point.string ?? point["text"]?.string else { return nil }
            let place = path + [.index(index)]
            return Point(path: point.string == nil ? place + [.key("text")] : place, text: text,
                         lines: (point["lines"]?.array ?? []).map(Ref.init), quote: point["quote"]?.string ?? "")
        }
    }

    mutating func set(_ text: String, at path: Path) { raw[path] = .string(text) }

    /// Points emptied while editing go away when the edit is saved.
    var cleaned: NotesBody { NotesBody(raw.droppingEmptyPoints()) }

    /// All of it as text to read.
    var blocks: [Prose.Block] {
        func part(_ title: String, _ points: [String]) -> [Prose.Block] {
            points.isEmpty ? [] : [.heading(title)] + points.map { .item(marker: "\u{2022}", text: $0) }
        }
        let words = summary.isEmpty ? summaryLine : summary
        return (words.isEmpty ? [] : [.paragraph(words)]) + part("Decisions", decisions.map(\.text))
            + topics.flatMap { part($0.title, $0.points.map(\.text)) } + part("Open questions", questions.map(\.text))
            + part("Still open from before", stillOpen.map(\.text)) + part("My notes", mine.map(\.text))
    }

    func markdown(meeting: Meeting, actions: [MeetingAction], marks: [MeetingMark]) -> String {
        var out = ["# \(title.isEmpty ? meeting.name : title)", ""]
        let people = (meeting.people ?? []).map(\.name).filter { !$0.isEmpty }
        let when = meeting.started.map { Say.date($0).formatted(date: .long, time: .shortened) }
        let about = [when, meeting.length.map(Say.length), people.isEmpty ? nil : people.joined(separator: ", ")]
        out += [about.compactMap { $0 }.joined(separator: " | "), ""]
        if !summary.isEmpty || !summaryLine.isEmpty { out += [summary.isEmpty ? summaryLine : summary, ""] }
        func section(_ title: String, _ lines: [String]) {
            if !lines.isEmpty { out += ["## \(title)", ""] + lines.map { "- \($0)" } + [""] }
        }
        section("Decisions", decisions.map(\.text))
        section("Actions", actions.filter { $0.state != "no" }.map { action in
            let due = Say.due(action.due)
            return [action.text, action.mine == true ? "me" : action.owner, due.isEmpty ? nil : "due \(due)"]
                .compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: ", ")
        })
        for topic in topics { section(topic.title, topic.points.map(\.text)) }
        section("Open questions", questions.map(\.text))
        section("Still open from before", stillOpen.map(\.text))
        section("My notes", (mine.isEmpty ? marks : mine).map(\.text))
        return out.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines) + "\n"
    }
}

nonisolated extension JSONValue {
    enum Step: Hashable, Sendable { case key(String), index(Int) }

    var array: [JSONValue]? { if case .array(let v) = self { v } else { nil } }

    /// The value at the end of a path. Setting it changes nothing when the path does not exist.
    subscript(path: [Step]) -> JSONValue? {
        get {
            guard let step = path.first else { return self }
            let rest = Array(path.dropFirst())
            switch step {
            case .key(let key): return self[key]?[rest]
            case .index(let index): return array.flatMap { $0.indices.contains(index) ? $0[index][rest] : nil }
            }
        }
        set {
            guard let step = path.first else { self = newValue ?? .null; return }
            let rest = Array(path.dropFirst())
            switch (step, self) {
            case (.key(let key), .object(var fields)):
                var inner = fields[key] ?? .null
                inner[rest] = newValue
                fields[key] = inner
                self = .object(fields)
            case (.index(let index), .array(var items)) where items.indices.contains(index):
                items[index][rest] = newValue
                self = .array(items)
            default: break
            }
        }
    }

    /// Without list entries whose text is empty.
    func droppingEmptyPoints() -> JSONValue {
        switch self {
        case .array(let items):
            .array(items.filter { item in
                guard let text = item.string ?? item["text"]?.string else { return true }
                return !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            }.map { $0.droppingEmptyPoints() })
        case .object(let fields): .object(fields.mapValues { $0.droppingEmptyPoints() })
        default: self
        }
    }
}
