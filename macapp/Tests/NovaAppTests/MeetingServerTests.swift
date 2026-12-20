import Foundation
import Testing
@testable import NovaApp

/// One whole made-up meeting over the real window server, with the same model the windows use. Skipped without one:
///
///     .venv/bin/python scripts/meeting_demo.py --speed 8 --data /tmp/nvm
///     NOVA_MEETING_DIR=/tmp/nvm macapp/build.sh --test
private nonisolated let meetingDir = ProcessInfo.processInfo.environment["NOVA_MEETING_DIR"]

@Suite(.serialized, .enabled(if: meetingDir != nil)) struct MeetingServerTests {
    private func wait(_ what: String, seconds: Double = 30, until isTrue: () -> Bool) async throws {
        let end = Date.now.addingTimeInterval(seconds)
        while !isTrue(), Date.now < end { try await Task.sleep(for: .milliseconds(20)) }
        try #require(isTrue(), "\(what)")
    }

    @Test func aMeetingFromTheOfferToTheNotes() async throws {
        let model = AppModel(folder: DataFolder(url: URL(filePath: meetingDir!))), meeting = model.meeting
        model.start()
        let coming: MeetingsComingReply = try await model.api.get("meetings/coming")
        let next = try #require(coming.meetings.first)
        #expect(next.brief?.open?.isEmpty == false && next.joins != nil)
        #expect(await model.change("POST", "meetings/brief", ["key": .string(next.key)])?.ok != false)
        try await wait("the brief") { meeting.brief?.key == next.key }
        meeting.putBriefAway()
        try await wait("offered") { meeting.phase == .offered }
        #expect(!(meeting.now.note ?? "").isEmpty && !(meeting.now.consentText ?? "").isEmpty && meeting.now.title?.isEmpty == false)
        meeting.command(.start)
        try await wait("live") { meeting.phase == .live }
        let id = try #require(meeting.meeting?.id)

        meeting.help("say")
        try await wait("an answer arriving") { meeting.cards.contains { $0.isAsked && $0.status == .streaming } }
        let card = try #require(meeting.cards.first { $0.isAsked })
        try await wait("the whole answer") { card.status == .done }
        #expect(!card.text.lead.isEmpty && card.text.lead.hasSuffix("."))
        meeting.help("follow", about: card, length: .short)
        try await wait("a follow-up") { meeting.cards.contains { $0.card.parentId == card.id && $0.status == .done } }
        meeting.help("ask", text: "What is the cookie rule?")
        try await wait("a checked answer") { meeting.cards.contains { $0.card.kind == "ask" && !($0.card.sources ?? []).isEmpty } }

        meeting.act(.pin, on: card)
        try await wait("pinned") { card.card.pinned == true }
        let dismissed = try #require(meeting.cards.last)
        meeting.act(.dismiss, on: dismissed)
        meeting.note("Call the bank today")
        try await wait("unfinished words") { !meeting.transcript.partial.isEmpty }
        try await wait("lines") { meeting.transcript.rows.count > 4 }

        meeting.command(.pause)
        try await wait("paused") { meeting.phase == .paused }
        meeting.command(.resume)
        try await wait("on again") { meeting.phase == .live }

        // A second window that comes late sees the same meeting.
        let late = MeetingModel(api: model.api)
        await late.reload()
        #expect(late.meeting?.id == id && late.transcript.rows.count >= 4)
        #expect(Set(late.cards.map(\.id)).isSuperset(of: [card.id]) && !late.cards.contains { $0.id == dismissed.id })
        #expect(late.marks.map(\.text) == ["Call the bank today"])

        meeting.command(.end)
        try await wait("writing") { meeting.phase == .writing || meeting.phase == .done }
        try await wait("the notes") { meeting.notes == .ready && meeting.phase == .done }
        #expect(model.alarmFree)
        #expect(meeting.trouble == nil)

        // The page.
        func page() async throws -> MeetingReply { try await model.api.get("meetings/\(id)") }
        let first = try await page()
        var notes = NotesBody(try #require(first.notes?.body))
        #expect(!notes.summary.isEmpty && !notes.decisions.isEmpty && first.marks?.count == 1)
        let transcript = Transcript()
        await meeting.readLines(of: id, into: transcript)
        #expect(transcript.rows.count == meeting.transcript.rows.count)
        let proof = try #require(notes.decisions.first?.lines.first)
        #expect(transcript.time(of: proof) != nil || transcript.rows.count < 12)

        notes.set("Friday instead", at: try #require(notes.decisions.first).path)
        #expect(await model.change("PUT", "meetings/\(id)/notes", ["body": notes.raw])?.ok != false)
        let edited = try await page()
        #expect(edited.notes?.writtenBy == "user" && edited.notes?.body.map(NotesBody.init)?.decisions.first?.text == "Friday instead")

        let actions = try #require(edited.actions)
        try #require(actions.count >= 2)
        #expect(await model.change("POST", "meetings/\(id)/actions/\(actions[0].id)", ["action": "accept"])?.ok != false)
        #expect(await model.change("POST", "meetings/\(id)/actions/\(actions[1].id)", ["action": "decline"])?.ok != false)
        #expect(try await page().actions?.prefix(2).map(\.state) == ["accepted", "no"])

        let version = edited.notes?.version ?? 0
        #expect(await model.change("POST", "meetings/\(id)/notes/rewrite", ["instruction": "shorter"])?.ok != false)
        try await wait("writing again") { meeting.notes == .writing }
        try await wait("written again") { meeting.notes == .ready }
        #expect(try await page().notes?.version ?? 0 > version)

        let versions: NotesVersionsReply = try await model.api.get("meetings/\(id)/notes")
        #expect(versions.versions.count >= 3 && versions.versions.first?.instruction == "shorter")
        let older: NotesVersionReply = try await model.api.get("meetings/\(id)/notes/\(version)")
        #expect(older.notes.body.map(NotesBody.init)?.decisions.first?.text == "Friday instead")
        #expect(await model.change("POST", "meetings/\(id)/notes/\(version)/restore")?.ok != false)
        #expect(try await page().notes?.body.map(NotesBody.init)?.decisions.first?.text == "Friday instead")

        let said = try #require(transcript.rows.last { $0.line.channel == "them" }?.line.text)
        let hits: MeetingsReply = try await model.api.get("meetings", ["q": said])
        #expect(hits.items.first { $0.id == id }?.match?.lineId != nil)

        let answer = try await meeting.ask("When do we launch?", about: nil)
        try await wait("an answer about all meetings") { meeting.answers[answer]?.status == .done }
        #expect(meeting.answers[answer]?.sources?.first?.lineId != nil)

        #expect(await model.change("PATCH", "meetings/\(id)", ["title": "Launch plan"])?.ok != false)
        let found: MeetingsReply = try await model.api.get("meetings", ["limit": "20", "q": "Launch plan"])
        #expect(found.items.contains { $0.id == id && $0.title == "Launch plan" } && (found.size?.meetings ?? 0) >= 2)
        #expect(await model.change("DELETE", "meetings/\(id)")?.ok != false)
        try await wait("gone") { meeting.phase == .none }
        let rest: MeetingsReply = try await model.api.get("meetings", ["limit": "20"])
        #expect(!rest.items.contains { $0.id == id })
    }
}

private extension AppModel {
    /// Nothing the pages sent was refused.
    var alarmFree: Bool { flash?.isProblem != true }
}
