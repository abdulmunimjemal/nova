import Foundation
import Observation

/// What was said in one meeting, in the order it was spoken. The words still being spoken are kept apart, so they
/// can change twice a second without touching the list.
@Observable
final class Transcript {
    nonisolated struct Row: Identifiable, Equatable {
        var line: MeetingLine
        /// The speaker is named where somebody new starts, or after a pause.
        var startsTurn: Bool
        var id: Ref { line.id }
    }

    private(set) var rows: [Row] = []
    /// The unfinished words of each side.
    private(set) var partial: [String: String] = [:]
    /// The people whose voices were told apart, by their id in this meeting.
    private(set) var speakers: [Ref: Speaker] = [:]

    var isEmpty: Bool { rows.isEmpty && partial.isEmpty }

    /// Add lines, or replace those already here. Late lines find their place by the time they were spoken.
    func take(_ lines: [MeetingLine]) {
        guard !lines.isEmpty else { return }
        var next = rows
        var known = lines.count > 8 ? Set(next.map(\.id)) : []
        for line in lines {
            if lines.count > 8 ? known.contains(line.id) : next.contains(where: { $0.id == line.id }),
               let old = next.lastIndex(where: { $0.id == line.id }) {
                if next[old].line.t0 == line.t0 { next[old].line = line; continue }
                next.remove(at: old)
            }
            known.insert(line.id)
            var place = next.count
            while place > 0, next[place - 1].line.t0 > line.t0 { place -= 1 }
            next.insert(Row(line: line, startsTurn: true), at: place)
            mark(&next, place)
            mark(&next, place + 1)
        }
        if next != rows { rows = next }
    }

    /// Unfinished words replace the last ones; none means the line is finished.
    func setPartial(_ text: String, channel: String) {
        let clean = text.trimmingCharacters(in: .whitespacesAndNewlines)
        let next = clean.isEmpty ? nil : clean
        if partial[channel] != next { partial[channel] = next }
    }

    func take(_ list: [Speaker]) {
        let next = Dictionary(list.map { ($0.id, $0) }) { $1 }
        if next != speakers { speakers = next }
    }

    /// Confirmed or corrected by the user: every line of this voice changes at once.
    func rename(_ id: Ref, to name: String) {
        speakers[id] = Speaker(id: id, name: name, sure: true, quote: speakers[id]?.quote)
    }

    func speaker(of line: MeetingLine) -> Speaker? {
        guard let id = line.speakerId else { return nil }
        return speakers[id] ?? Speaker(id: id, name: line.speaker)
    }

    /// Was this read from a shared screen?
    func isScreen(_ id: Ref) -> Bool { rows.last { $0.id == id }?.line.channel == "screen" }

    /// Who said this line, in words.
    func who(_ line: MeetingLine) -> String {
        switch line.channel {
        case "me": return "You"
        case "screen": return "On screen"
        default: break
        }
        if let speaker = speaker(of: line) { return speaker.isGuess ? "Perhaps \(speaker.label)" : speaker.label }
        if let name = line.speaker, !name.isEmpty { return name }
        return line.channel == "room" ? "Near you" : "The call"
    }

    /// Everything said, as text to paste somewhere.
    var plain: String {
        var out: [String] = []
        for row in rows {
            if row.line.channel == "gap" { out += ["", "(\(row.line.text.isEmpty ? "Not heard" : row.line.text))"]; continue }
            if row.startsTurn { out += ["", "\(who(row.line)), \(Say.clock(seconds: row.line.t0))"] }
            out.append(row.line.text)
        }
        return out.dropFirst().joined(separator: "\n")
    }

    func clear() {
        rows = []
        speakers = [:]
        partial = [:]
    }

    func time(of id: Ref) -> Double? { rows.last { $0.id == id }?.line.t0 }

    private func mark(_ rows: inout [Row], _ index: Int) {
        guard rows.indices.contains(index) else { return }
        guard index > 0 else { rows[index].startsTurn = true; return }
        let (before, line) = (rows[index - 1].line, rows[index].line)
        rows[index].startsTurn = before.channel != line.channel || before.speakerId != line.speakerId
            || (line.speakerId == nil && before.speaker != line.speaker)
            || line.t0 - (before.t1 ?? before.t0) > 60
    }
}
