import Foundation

// What the engine sends about meetings (novakit/ui/README.md, /api/meetings and the events in area "meeting").
// A meeting starts and ends at epoch seconds. Everything inside it counts in seconds from its start, and the ids of
// lines and cards count from 1 in each meeting.

/// An id as the engine gave it, a number or a word, and sent back the same way.
nonisolated struct Ref: Codable, Hashable, Sendable, CustomStringConvertible {
    let value: JSONValue

    init(_ value: JSONValue) { self.value = value }
    init(_ number: Int) { value = .number(Double(number)) }
    init(_ text: String) { value = .string(text) }
    /// Back from an address, where a number and its digits look the same.
    init(id: String) { value = Int(id).map { .number(Double($0)) } ?? .string(id) }
    init(from decoder: Decoder) throws { value = try JSONValue(from: decoder) }
    func encode(to encoder: Encoder) throws { try value.encode(to: encoder) }
    /// As it stands in an address.
    var description: String {
        if case .number(let n) = value { return String(Int64(n)) }
        return value.text
    }
}

/// One help card, whole, with all its text so far.
nonisolated struct MeetingCard: Decodable, Equatable, Sendable {
    enum Status: String, Decodable, Sendable { case thinking, streaming, checking, done, failed, cancelled }
    /// A page in the web, an earlier meeting, or something that only has a name.
    struct Source: Decodable, Hashable, Sendable { var title: String?; var url: String?; var meetingId: Ref? }

    var id: Ref
    var run: Int?
    var kind: String?
    var origin: String?
    var question: String?
    var text: String?
    var status: Status?
    var sources: [Source]?
    var lines: [Ref]?
    var t: Double?
    var pinned: Bool?
    var parentId: Ref?
    var error: String?
    var errorCode: String?
    var meetingId: Ref?
    var dismissedAt: Double?
}

nonisolated struct MeetingLine: Decodable, Identifiable, Equatable, Sendable {
    var id: Ref
    /// When the words began and ended.
    var t0: Double
    var t1: Double?
    /// "them", "me", "room" (someone else near this Mac), "screen" (read from a shared screen) or "gap" (nothing was
    /// heard).
    var channel: String
    var speaker: String?
    var speakerId: Ref?
    var text: String
}

/// One voice in a meeting. The name is kept here and not on the lines, so one correction renames every line.
nonisolated struct Speaker: Decodable, Identifiable, Equatable, Sendable {
    var id: Ref
    var name: String?
    /// False while the name is only a guess.
    var sure: Bool?
    /// Where the name comes from: "window", "calendar", "talk", "user" or "".
    var source: String?
    /// What gave the name away. For "talk" it is the sentence that was said.
    var quote: String?

    var isGuess: Bool { !(name ?? "").isEmpty && sure == false }
    /// Why Nova thinks so, with quotation marks only around words somebody said.
    var proof: String? {
        guard let quote, !quote.isEmpty else { return nil }
        return source == nil || source == "talk" ? "\u{201C}\(quote)\u{201D}" : quote
    }
    var label: String { name.flatMap { $0.isEmpty ? nil : $0 } ?? "Person \(id)" }
}

nonisolated struct MeetingMark: Decodable, Equatable, Sendable {
    var id: Ref?
    var t: Double?
    var text: String
}

nonisolated struct Person: Decodable, Hashable, Sendable {
    var name: String
    init(from decoder: Decoder) throws {
        let value = try JSONValue(from: decoder)
        name = value.string ?? value["name"]?.string ?? value["email"]?.string ?? ""
    }
    init(_ name: String) { self.name = name }
}

nonisolated struct Meeting: Decodable, Equatable, Identifiable, Sendable {
    var id: Ref
    var app: String?
    var title: String?
    var started: Double?
    var ended: Double?
    var state: String?
    var people: [Person]?
    var about: String?
    var summaryLine: String?
    var openActions: Int?
    /// "writing", "waiting", "ready", "failed" or "none", and why in a sentence.
    var notesState: String?
    var notesReason: String?
    var costUsd: Double?
    /// In a search: the best line with the words.
    var match: Match?

    struct Match: Decodable, Equatable, Sendable { var lineId: Ref?; var t: Double?; var speaker: String?; var text: String }

    /// The title, or the app's name until somebody gave it one.
    var name: String {
        if let title, !title.isEmpty { return title }
        return (app ?? "").isEmpty ? "Meeting" : app!
    }
    var length: Double? { started.flatMap { start in ended.map { max(0, $0 - start) } } }
}

/// What Nova found out before a meeting, in half a minute of reading. Each point names the sources it rests on.
nonisolated struct MeetingBrief: Decodable, Equatable, Sendable {
    /// "name" only where the point is about a person.
    struct Point: Decodable, Hashable, Sendable { var name: String?; var text: String; var sources: [Int]? }
    struct Source: Decodable, Equatable, Sendable {
        var n: Int
        var kind: String?
        var label: String?
        var title: String?
        var link: String?
        var meetingId: Ref?
    }

    var key: String
    /// Set once the meeting has begun.
    var meetingId: Ref?
    var title: String?
    var starts: Double?
    var ends: Double?
    var people: [Person]?
    /// Where to join the call.
    var link: String?
    var about: Point?
    var who: [Point]?
    var left: [Point]?
    var open: [Point]?
    var ready: [Point]?
    /// Why there are no points, in a sentence.
    var line: String?
    /// Places that could not be read, each in a sentence.
    var missing: [String]?
    var sources: [Source]?

    var name: String { title.flatMap { $0.isEmpty ? nil : $0 } ?? "Your next meeting" }
    var guests: String { (people ?? []).map(\.name).filter { !$0.isEmpty }.joined(separator: ", ") }
    var joins: URL? { MeetingComing.address(link) }
    func sources(of point: Point) -> [Source] { (point.sources ?? []).compactMap { n in sources?.first { $0.n == n } } }
}

/// A meeting in the calendar that is still to come.
nonisolated struct MeetingComing: Decodable, Equatable, Identifiable, Sendable {
    var key: String
    var title: String?
    var starts: Double
    var people: [Person]?
    var link: String?
    var brief: MeetingBrief?
    var id: String { key }
    var joins: URL? { Self.address(link) }

    /// A calendar is written by others: only web addresses open.
    static func address(_ link: String?) -> URL? {
        link.flatMap(URL.init(string:)).flatMap { ["https", "http"].contains($0.scheme?.lowercased()) ? $0 : nil }
    }
}

/// How loud each side is: a switch or a level, whichever the engine sends.
nonisolated struct Channels: Decodable, Equatable, Sendable {
    var them = 0.0
    var me = 0.0

    init(them: Double = 0, me: Double = 0) { (self.them, self.me) = (them, me) }
    init(from decoder: Decoder) throws {
        let value = try JSONValue(from: decoder)
        them = Self.level(value["them"])
        me = Self.level(value["me"])
    }
    private static func level(_ value: JSONValue?) -> Double { value?.number ?? (value?.bool == true ? 1 : 0) }
}

/// GET /api/meetings/live
nonisolated struct LiveMeetingReply: Decodable, Sendable {
    var meeting: Meeting?
    var cards: [MeetingCard]?
    var partial: [String: String]?
    var speakers: [Speaker]?
    var brief: MeetingBrief?
    var now: MeetingNow

    private enum Key: String, CodingKey { case meeting, cards, partial, speakers, brief }
    init(from decoder: Decoder) throws {
        let box = try decoder.container(keyedBy: Key.self)
        meeting = try box.decodeIfPresent(Meeting.self, forKey: .meeting)
        cards = try box.decodeIfPresent([MeetingCard].self, forKey: .cards)
        partial = try box.decodeIfPresent([String: String].self, forKey: .partial)
        speakers = try box.decodeIfPresent([Speaker].self, forKey: .speakers)
        brief = try box.decodeIfPresent(MeetingBrief.self, forKey: .brief)
        now = try MeetingNow(from: decoder)
    }
}

/// The state of the call: the event meeting.state, and part of /api/meetings/live.
nonisolated struct MeetingNow: Decodable, Equatable, Sendable {
    var id: Ref?
    /// "off", "offered", "live", "paused", "ending", "writing" or "done".
    var state: String?
    var app: String?
    var title: String?
    var started: Double?
    /// "help" or "notes_only".
    var mode: String?
    var channels: Channels?
    /// Nil when Nova cannot see it.
    var muted: Bool?
    /// What others share on their screen is being read now.
    var readingScreen: Bool?
    var problem: String?
    var problemCode: String?
    /// False while Nova cannot tell whether this is a call at all.
    var sure: Bool?
    /// Nobody has talked for long: the meeting ends then, unless somebody does or the user says to keep going.
    var endsAt: Double?
    /// The small line of the offer, and a sentence to paste in the call's chat.
    var note: String?
    var consentText: String?
}

nonisolated struct MeetingLineEvent: Decodable, Sendable { var meetingId: Ref?; var line: MeetingLine }
nonisolated struct MeetingPartialEvent: Decodable, Sendable { var meetingId: Ref?; var channel: String; var text: String }
nonisolated struct MeetingSpeakersEvent: Decodable, Sendable { var meetingId: Ref?; var speakers: [Speaker] }
nonisolated struct MeetingNotesEvent: Decodable, Sendable { var meetingId: Ref?; var state: String; var version: Int? }
nonisolated struct MeetingBriefEvent: Decodable, Sendable { var brief: MeetingBrief? }
nonisolated struct MeetingsComingReply: Decodable, Sendable { var meetings: [MeetingComing] }
nonisolated struct MeetingChangedEvent: Decodable, Sendable { var meetingId: Ref?; var deleted: Bool? }

/// An answer about one meeting or all of them; like a card, always with all its text so far.
nonisolated struct MeetingAnswer: Decodable, Equatable, Sendable {
    struct Source: Decodable, Hashable, Sendable {
        var meetingId: Ref?
        var lineId: Ref?
        var title: String?
        var t: Double?
    }
    var answerId: Ref
    var text: String?
    var status: MeetingCard.Status?
    var sources: [Source]?
    var error: String?
}

nonisolated struct HelpReply: Decodable, Sendable { var cardId: Ref?; var run: Int?; var ok: Bool?; var error: String? }
nonisolated struct AnswerReply: Decodable, Sendable { var answerId: Ref?; var ok: Bool?; var error: String? }
nonisolated struct MeetingsReply: Decodable, Sendable {
    struct Size: Decodable, Equatable, Sendable { var meetings: Int; var bytes: Double }
    var items: [Meeting]
    var next: JSONValue?
    var size: Size?
}
nonisolated struct LinesReply: Decodable, Sendable { var lines: [MeetingLine]; var next: JSONValue? }

nonisolated struct MeetingAction: Decodable, Equatable, Identifiable, Sendable {
    var id: Ref
    var text: String
    var owner: String?
    var mine: Bool?
    var due: JSONValue?
    var stated: Bool?
    var confirmed: Bool?
    var lines: [Ref]?
    var quote: String?
    /// "proposed", "accepted" or "no".
    var state: String?
}

/// GET /api/meetings/<id>/notes and /notes/<version>
nonisolated struct NotesVersionsReply: Decodable, Sendable { var versions: [MeetingReply.Version] }
nonisolated struct NotesVersionReply: Decodable, Sendable { var notes: MeetingReply.Notes }

/// GET /api/meetings/<id>
nonisolated struct MeetingReply: Decodable, Sendable {
    struct Notes: Decodable, Equatable, Sendable { var version: Int?; var body: JSONValue?; var writtenBy: String? }
    /// An older state of the notes, as the list of versions tells it.
    struct Version: Decodable, Equatable, Identifiable, Sendable {
        var version: Int
        var writtenBy: String?
        var instruction: String?
        var t: Double?
        var summaryLine: String?
        var id: Int { version }
    }
    var meeting: Meeting
    var notes: Notes?
    var actions: [MeetingAction]?
    var marks: [MeetingMark]?
    var cards: [MeetingCard]?
    var speakers: [Speaker]?
    var costUsd: Double?
    /// Where the meeting's page in Nova's memory is, a Markdown file.
    var page: String?
    /// What Nova found out before it.
    var brief: MeetingBrief?
}
