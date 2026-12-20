import Foundation
import Observation

/// One help card on screen. An object of its own, so words arriving on one card redraw only that card.
@Observable
final class LiveCard: Identifiable {
    let id: Ref
    private(set) var card: MeetingCard
    private(set) var text = CardText()
    /// A new run has started and its first words are not here yet: the old answer stays, dimmed.
    private(set) var isBeingReplaced = false
    @ObservationIgnored let arrived: Date
    @ObservationIgnored private(set) var finished: Date?

    init(_ card: MeetingCard, now: Date = .now) {
        (id, self.card, arrived) = (card.id, card, now)
        read(card, now)
    }

    var status: MeetingCard.Status { card.status ?? .done }
    var isWorking: Bool { [.thinking, .streaming, .checking].contains(status) }
    /// The user asked for it, so it may take the screen; the others may not.
    var isAsked: Bool { card.origin != "auto" }
    var isEmpty: Bool { text.isEmpty }

    /// Put a newer state of the card in. False when it is an old one that came late or twice.
    @discardableResult
    func take(_ next: MeetingCard, now: Date = .now) -> Bool {
        let (oldRun, newRun) = (card.run ?? 0, next.run ?? 0)
        if newRun < oldRun { return false }
        let old = card.text ?? "", new = next.text ?? ""
        if newRun == oldRun {
            if status == .cancelled, next.status != .cancelled { return false }
            if !isWorking, next.status == .thinking || next.status == .streaming { return false }
            if isWorking, next.status == .streaming || next.status == .thinking, new.count < old.count, old.hasPrefix(new) {
                return false
            }
        }
        if next == card { return false }
        card = next
        read(next, now)
        return true
    }

    private func read(_ card: MeetingCard, _ now: Date) {
        let words = card.text ?? ""
        if words.isEmpty, !text.isEmpty, isWorking {
            isBeingReplaced = true
        } else {
            isBeingReplaced = false
            var next = text
            next.take(words, isWhole: !isWorking || status == .checking)
            if next != text { text = next }
        }
        finished = isWorking ? nil : finished ?? now
    }
}

/// The meeting happening now: its state, the help cards and what is being said. Fed by the event stream; after a
/// gap it reads everything again.
@Observable
final class MeetingModel {
    enum Phase: Equatable { case none, offered, live, paused, ending, writing, done }
    enum Notes: String { case writing, ready, failed }

    let api: API
    private(set) var meeting: Meeting?
    /// Counts the meetings since the app started. Meetings that are not stored all have id 0; this tells them apart.
    private(set) var serial = 0
    private(set) var phase = Phase.none
    private(set) var channels = Channels()
    /// True and false when Nova can see it, nil when it cannot.
    private(set) var muted: Bool?
    private(set) var problem: String?
    private(set) var now = MeetingNow()
    private(set) var cards: [LiveCard] = []
    private(set) var marks: [MeetingMark] = []
    private(set) var notes: Notes?
    private(set) var answers: [Ref: MeetingAnswer] = [:]
    /// What Nova found out about the meeting that is about to start, while its card is up.
    private(set) var brief: MeetingBrief?
    let transcript = Transcript()
    /// A press that failed, in words, until the next press.
    var trouble: String?
    /// Presses on their way to the engine, by kind.
    private(set) var asking: Set<String> = []
    /// When somebody on each side was last heard.
    private(set) var heard: [String: Date] = [:]

    @ObservationIgnored private var removed: Set<Ref> = []

    init(api: API) { self.api = api }

    var isOn: Bool { [.live, .paused, .ending].contains(phase) }
    var isNotesOnly: Bool { now.mode == "notes_only" }
    /// Why there are no notes, in a sentence.
    var notesReason: String? { meeting?.notesReason.flatMap { $0.isEmpty ? nil : $0 } }
    var newest: LiveCard? { cards.last }
    var isThinking: Bool { cards.contains { $0.status == .thinking } || !asking.isEmpty }

    // MARK: Events

    /// One event of the stream. Returns the areas of the main window that changed with it.
    @discardableResult
    func take(_ kind: String, _ data: JSONValue) -> [String] {
        switch kind {
        case "meeting.state":
            guard let event: MeetingNow = Self.read(data) else { return [] }
            return take(event) ? ["meetings"] : []
        case "meeting.line":
            guard let event: MeetingLineEvent = Self.read(data), isThisMeeting(event.meetingId) else { return [] }
            transcript.setPartial("", channel: event.line.channel)
            transcript.take([event.line])
            heard[event.line.channel] = .now
        case "meeting.partial":
            guard let event: MeetingPartialEvent = Self.read(data), isThisMeeting(event.meetingId) else { return [] }
            transcript.setPartial(event.text, channel: event.channel)
            heard[event.channel] = .now
        case "meeting.card":
            if let card: MeetingCard = Self.read(data), isThisMeeting(card.meetingId) { take(card) }
        case "meeting.speakers":
            guard let event: MeetingSpeakersEvent = Self.read(data) else { return [] }
            if isThisMeeting(event.meetingId) { transcript.take(event.speakers) }
            return ["meetings"]
        case "meeting.notes":
            guard let event: MeetingNotesEvent = Self.read(data) else { return [] }
            if isThisMeeting(event.meetingId), let state = Notes(rawValue: event.state) { notes = state }
            return ["meetings"]
        case "meeting.answer":
            if let answer: MeetingAnswer = Self.read(data) { take(answer) }
        case "meeting.brief":
            if let event: MeetingBriefEvent = Self.read(data), event.brief != brief { brief = event.brief }
        case "meeting.changed":
            guard let event: MeetingChangedEvent = Self.read(data) else { return [] }
            if event.deleted == true, phase == .done || phase == .writing, isThisMeeting(event.meetingId) {
                begin(nil)
                phase = .none
            }
            return ["meetings"]
        default: break
        }
        return []
    }

    /// True when something the pages of the main window show has changed, not only the sound levels.
    private func take(_ event: MeetingNow) -> Bool {
        let before = (meeting, phase)
        if event.state == "off" {
            if phase != .none { begin(nil); phase = .none }
            return before.1 != phase
        }
        // Id 0 is a meeting that is not stored: another start means another meeting.
        if let id = event.id, id != meeting?.id || (id == Ref(0) && event.started != meeting?.started && phase == .done) {
            begin(id)
        }
        if now != event { now = event }
        // An offer can come before its meeting has an id. What is left of the last one goes.
        if event.state == "offered", event.id == nil, meeting?.id != nil, phase != .offered { begin(nil) }
        var next = meeting ?? event.id.map { Meeting(id: $0) }
        next?.state = event.state
        if let app = event.app { next?.app = app }
        if let title = event.title { next?.title = title }
        if let started = event.started { next?.started = started }
        if next != meeting { meeting = next }
        set(phase: event.state ?? "live")
        if let channels = event.channels { hear(channels) }
        if muted != event.muted { muted = event.muted }
        let words = event.problem.flatMap { $0.isEmpty ? nil : $0 }
        if problem != words { problem = words }
        return before.0 != meeting || before.1 != phase
    }

    func take(_ card: MeetingCard, now: Date = .now) {
        if card.dismissedAt != nil { removed.insert(card.id); cards.removeAll { $0.id == card.id } }
        guard !removed.contains(card.id) else { return }
        if let known = cards.first(where: { $0.id == card.id }) {
            known.take(card, now: now)
            if known.status == .cancelled, known.isEmpty { cards.removeAll { $0.id == card.id } }
            return
        }
        if card.status == .cancelled, (card.text ?? "").isEmpty { return }
        let live = LiveCard(card, now: now)
        // By time, after everything already there: a card that comes late does not push others around.
        var place = cards.count
        if let t = card.t { while place > 0, let before = cards[place - 1].card.t, before > t { place -= 1 } }
        cards.insert(live, at: place)
    }

    func take(_ answer: MeetingAnswer) {
        if let old = answers[answer.answerId] {
            let isOver = old.status == .done || old.status == .failed
            if isOver, answer.status == .streaming || answer.status == .thinking { return }
            if answer.status == .streaming, let was = old.text, let now = answer.text, now.count < was.count,
               was.hasPrefix(now) { return }
        }
        answers[answer.answerId] = answer
    }

    private func isThisMeeting(_ id: Ref?) -> Bool { id == nil || id == meeting?.id }

    private func hear(_ next: Channels) {
        if next != channels { channels = next }
        if next.them > 0.05 { heard["them"] = .now }
        if next.me > 0.05 { heard["me"] = .now }
    }

    private func set(phase name: String) {
        let next: Phase = switch name {
        case "offered": .offered
        case "paused": .paused
        case "ending": .ending
        case "writing": .writing
        case "done": .done
        case "off", "": .none
        default: .live
        }
        if next == .writing, notes == nil { notes = .writing }
        if next != phase { phase = next }
    }

    private func begin(_ id: Ref?) {
        meeting = id.map { Meeting(id: $0) }
        serial += 1
        (cards, marks, notes, trouble, problem, muted) = ([], [], nil, nil, nil, nil)
        (asking, removed, heard, channels) = ([], [], [:], Channels())
        transcript.clear()
    }

    static func read<T: Decodable>(_ data: JSONValue) -> T? {
        (try? JSONEncoder().encode(data)).flatMap { try? API.decoder.decode(T.self, from: $0) }
    }

    // MARK: Reading everything again

    /// After the first connection and after every gap in the events.
    func reload() async {
        guard let reply: LiveMeetingReply = try? await api.get("meetings/live") else { return }
        take(reply)
        guard let id = meeting?.id, phase != .offered, phase != .none else { return }
        await readLines(of: id, into: transcript)
        if let whole: MeetingReply = try? await api.get("meetings/\(id)"), meeting?.id == id {
            marks = whole.marks ?? marks
        }
    }

    func take(_ reply: LiveMeetingReply) {
        _ = take(reply.now)
        if brief != reply.brief { brief = reply.brief }
        guard phase != .none else { return }
        if let whole = reply.meeting, whole.id == meeting?.id, whole != meeting { meeting = whole }
        // A window that comes late has missed the event that said the notes are there.
        if let state = reply.meeting?.notesState.flatMap(Notes.init), !isOn, notes != state { notes = state }
        if let speakers = reply.speakers { transcript.take(speakers) }
        for (channel, text) in reply.partial ?? [:] { transcript.setPartial(text, channel: channel) }
        let list = (reply.cards ?? []).filter { $0.dismissedAt == nil }
        let ids = Set(list.map(\.id))
        if cards.contains(where: { !ids.contains($0.id) }) { cards.removeAll { !ids.contains($0.id) } }
        list.forEach { take($0) }
    }

    /// All lines of a meeting, a page at a time.
    func readLines(of id: Ref, into transcript: Transcript) async {
        var query = ["limit": "500"]
        while let reply: LinesReply = try? await api.get("meetings/\(id)/lines", query), !Task.isCancelled {
            if transcript === self.transcript, meeting?.id != id { return }
            transcript.take(reply.lines)
            guard let next = reply.next, next != .null, !reply.lines.isEmpty, next.text != query["after"] else { return }
            query["after"] = Ref(next).description
        }
    }

    // MARK: What the user does

    enum Command: String { case start, notesOnly = "notes_only", decline, notACall = "not_a_call", pause, resume, keepGoing = "keep_going", end }

    func command(_ command: Command) {
        trouble = nil
        Task {
            await attempt { _ = try await self.api.send("POST", "meetings/live/command",
                                                        ["cmd": .string(command.rawValue)]) as Reply }
        }
    }

    /// The card goes at once; the engine forgets that it was up.
    func putBriefAway() {
        brief = nil
        Task { await attempt { _ = try await self.api.send("DELETE", "meetings/brief", [:]) as Reply } }
    }

    enum Length: String { case short, long }

    /// Seconds since the meeting began.
    private func seconds(at time: Date) -> Double {
        max(0, time.timeIntervalSince1970 - (meeting?.started ?? time.timeIntervalSince1970))
    }

    /// Ask for help. The card comes as an event; the button shows it was pressed until then.
    func help(_ kind: String, text: String? = nil, about card: LiveCard? = nil, seesScreen: Bool = false,
              length: Length? = nil, thinks: Bool = false, paysMore: Bool = false) {
        let key = card.map { "\(kind) \($0.id) \(length?.rawValue ?? text ?? "") \(thinks)" } ?? kind
        guard asking.insert(key).inserted else { return }
        trouble = nil
        var body: [String: JSONValue] = ["kind": .string(kind)]
        if let text { body["text"] = .string(text) }
        if let card { body["card_id"] = card.id.value }
        if seesScreen { body["screen"] = true }
        if let length { body["length"] = .string(length.rawValue) }
        if thinks { body["think"] = true }
        if paysMore { body["confirm_cost"] = true }
        Task {
            await attempt {
                let reply: HelpReply = try await self.api.send("POST", "meetings/live/help", .object(body))
                if reply.ok == false { throw APIError.refused(reply.error ?? "Nothing came back.") }
            }
            asking.remove(key)
        }
    }

    enum CardAction: String { case dismiss, pin, unpin, cancel, retry }

    func act(_ action: CardAction, on card: LiveCard) {
        guard let id = meeting?.id else { return }
        if action == .dismiss {
            removed.insert(card.id)
            cards.removeAll { $0.id == card.id }
        }
        Task {
            await attempt { _ = try await self.api.send("POST", "meetings/\(id)/cards/\(card.id)",
                                                        ["action": .string(action.rawValue)]) as Reply }
        }
    }

    /// Who this voice is. The old name comes back if the engine says no.
    func name(_ speaker: Speaker, _ name: String, in id: Ref, _ transcript: Transcript) {
        let before = Array(transcript.speakers.values)
        transcript.rename(speaker.id, to: name)
        Task {
            let isSaved = await attempt {
                let reply: Reply = try await self.api.send("POST", "meetings/\(id)/speakers/\(speaker.id)", ["name": .string(name)])
                if reply.ok == false { throw APIError.refused(reply.error ?? "The name was not saved.") }
            }
            if !isSaved { transcript.take(before) }
        }
    }

    func keep(_ mark: MeetingMark) { marks.append(mark) }

    /// The user's own note. It shows at once and is sent with the time it was begun.
    func note(_ text: String, at time: Date = .now) {
        let clean = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !clean.isEmpty else { return }
        let mark = MeetingMark(id: nil, t: seconds(at: time), text: clean)
        keep(mark)
        Task {
            let isSaved = await attempt { _ = try await self.api.send("POST", "meetings/live/marks", ["text": .string(clean),
                "t": .number(mark.t ?? 0)]) as Reply }
            if !isSaved { marks.removeAll { $0 == mark } ; lostNote = clean }
        }
    }
    /// A note that could not be saved goes back into the field.
    var lostNote: String?

    /// Ask about one meeting, or about all of them. The answer arrives under the id that comes back.
    func ask(_ text: String, about id: Ref?) async throws -> Ref {
        var body: [String: JSONValue] = ["text": .string(text)]
        if let id { body["meeting_id"] = id.value }
        let reply: AnswerReply = try await api.send("POST", "meetings/ask", .object(body), timeout: 60)
        guard let answer = reply.answerId else { throw APIError.refused(reply.error ?? "No answer came back.") }
        return answer
    }

    @discardableResult
    private func attempt(_ work: () async throws -> Void) async -> Bool {
        do { try await work(); return true }
        catch is CancellationError { return false }
        catch { trouble = error.localizedDescription; return false }
    }
}
