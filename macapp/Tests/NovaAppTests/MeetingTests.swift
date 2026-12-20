import AppKit
import Foundation
import SwiftUI
import Testing
@testable import NovaApp

private func json(_ text: String) -> JSONValue { try! JSONDecoder().decode(JSONValue.self, from: Data(text.utf8)) }

private func card(run: Int = 1, _ status: MeetingCard.Status, _ text: String = "") -> MeetingCard {
    card(1, run: run, status, text)
}

private func card(_ id: Int, run: Int = 1, _ status: MeetingCard.Status, _ text: String = "", origin: String = "press",
                  t: Double = 1) -> MeetingCard {
    MeetingCard(id: Ref(id), run: run, origin: origin, text: text, status: status, t: t)
}

private func line(_ id: Int, _ t0: Double, _ channel: String = "them", _ text: String = "Words") -> MeetingLine {
    MeetingLine(id: Ref(id), t0: t0, t1: t0 + 2, channel: channel, text: text)
}

@Suite struct CardTextTests {
    @Test func aWordShowsOnceItIsWhole() {
        var text = CardText()
        text.take("Yes, the fif", isWhole: false)
        #expect(text.lead == "Yes, the")
        text.take("Yes, the fifth works", isWhole: true)
        #expect(text.lead == "Yes, the fifth works" && text.rest.isEmpty)
    }

    /// Whatever the pieces, what stands on screen is only ever added to.
    @Test func streamingNeverMovesWhatIsThere() {
        let whole = "Yes, the fifth works. The draft says the twelfth, so ask Mr. Alex to change it. Offer the eighth."
        var text = CardText(), lead = ""
        for end in 1...whole.count {
            text.take(String(whole.prefix(end)), isWhole: false)
            #expect(text.lead.hasPrefix(lead), "at \(end)")
            lead = text.lead
        }
        text.take(whole, isWhole: true)
        #expect(text.lead == "Yes, the fifth works.")
        #expect(text.rest.count == 1)
    }

    @Test func anotherAnswerIsSplitAnew() {
        var text = CardText.whole("First one. More.")
        text.take("A different sentence. And more.", isWhole: true)
        #expect(text.lead == "A different sentence.")
    }

    @Test func aListHasNoStrongSentence() {
        let text = CardText.whole("- One\n- Two")
        #expect(text.lead.isEmpty && !text.rest.isEmpty)
    }

    @Test func knowsTheDirectionOfEachText() {
        #expect(CardText.whole("نعم، الخامس مناسب. اطلب تغيير التاريخ.").isRightToLeft)
        #expect(!CardText.whole("Yes. نعم").isRightToLeft)
        #expect(Direction.isRightToLeft("12:30") == nil)
    }

    @Test func textWithoutSpacesIsNotHeldBack() {
        #expect(CardText.wholeWords("可以，五号没问题") == "可以，五号没问题")
        #expect(CardText.wholeWords("half a wor") == "half a ")
    }
}

@Suite struct LiveCardTests {
    @Test func everyUpdateIsTheWholeText() {
        let live = LiveCard(card(.streaming, "Yes, "))
        #expect(live.take(card(.streaming, "Yes, the fifth ")))
        #expect(live.text.lead == "Yes, the fifth")
        #expect(live.take(card(.done, "Yes, the fifth.")))
        #expect(live.text.lead == "Yes, the fifth." && live.finished != nil)
    }

    @Test func lateAndRepeatedUpdatesChangeNothing() {
        let live = LiveCard(card(.streaming, "Yes, the fifth "))
        #expect(!live.take(card(.streaming, "Yes, ")))
        #expect(!live.take(card(.streaming, "Yes, the fifth ")))
        live.take(card(.done, "Yes, the fifth."))
        #expect(!live.take(card(.streaming, "Yes, the fifth")))
        #expect(!live.take(card(.thinking)))
        #expect(live.status == .done)
    }

    @Test func aNewRunKeepsTheOldWordsUntilItsOwnCome() {
        let live = LiveCard(card(.done, "Old answer."))
        live.take(card(run: 2, .thinking))
        #expect(live.isBeingReplaced && live.text.lead == "Old answer.")
        #expect(!live.take(card(run: 1, .done, "Old answer, late.")))
        live.take(card(run: 2, .streaming, "New one "))
        #expect(!live.isBeingReplaced && live.text.lead == "New one")
    }

    @Test func aCancelledRunStaysCancelled() {
        let live = LiveCard(card(.streaming, "Yes "))
        live.take(card(.cancelled, "Yes "))
        #expect(!live.take(card(.done, "Yes, all of it.")))
    }
}

@Suite struct MeetingModelTests {
    private let model = MeetingModel(api: API(folder: DataFolder(url: URL(filePath: "/nowhere"))))

    private func state(_ state: String, id: Int = 4, started: Double = 100, more: String = "") {
        model.take("meeting.state", json(#"{"id":\#(id),"state":"\#(state)","started":\#(started),"title":"Plan"\#(more)}"#))
    }

    @Test func unfinishedWordsAreReplacedThenBecomeALine() {
        state("live")
        model.take("meeting.partial", json(#"{"meeting_id":4,"channel":"them","text":"Can you"}"#))
        model.take("meeting.partial", json(#"{"meeting_id":4,"channel":"them","text":"Can you send it"}"#))
        model.take("meeting.partial", json(#"{"meeting_id":4,"channel":"me","text":"Yes"}"#))
        #expect(model.transcript.partial == ["them": "Can you send it", "me": "Yes"])
        let line = json(#"{"meeting_id":4,"line":{"id":1,"t0":3,"t1":5,"channel":"them","text":"Can you send it today?"}}"#)
        model.take("meeting.line", line)
        model.take("meeting.line", line)
        #expect(model.transcript.partial == ["me": "Yes"])
        #expect(model.transcript.rows.map(\.line.text) == ["Can you send it today?"])
    }

    @Test func eventsOfAnotherMeetingAreIgnored() {
        state("live")
        model.take("meeting.partial", json(#"{"meeting_id":3,"channel":"them","text":"Old"}"#))
        model.take("meeting.card", json(#"{"meeting_id":3,"id":1,"run":1,"status":"done","text":"Old"}"#))
        #expect(model.transcript.isEmpty && model.cards.isEmpty)
    }

    @Test func cardsKeepTheirPlaceWhateverTheOrder() {
        state("live")
        model.take(card(2, .done, "Two", t: 20))
        model.take(card(3, .streaming, "Three ", t: 30))
        model.take(card(1, .done, "One", t: 10))
        model.take(card(2, run: 2, .done, "Two again", t: 20))
        #expect(model.cards.map(\.text.lead) == ["One", "Two again", "Three"])
    }

    @Test func aDismissedCardDoesNotComeBack() {
        state("live")
        model.take(card(1, .done, "One"))
        model.act(.dismiss, on: model.cards[0])
        model.take(card(1, run: 2, .streaming, "One "))
        #expect(model.cards.isEmpty)
    }

    @Test func aPressThatWasReplacedBeforeItAnsweredLeavesNothing() {
        state("live")
        model.take(card(1, .thinking))
        model.take(card(1, .cancelled))
        #expect(model.cards.isEmpty)
    }

    @Test func theNextMeetingStartsEmpty() {
        state("live")
        model.take(card(1, .done, "One"))
        model.act(.dismiss, on: model.cards[0])
        model.transcript.take([line(1, 1)])
        let before = model.serial
        state("offered", id: 5)
        #expect(model.serial != before && model.phase == .offered && model.transcript.isEmpty)
        state("live", id: 5)
        model.take(card(1, .done, "Another one"))
        #expect(model.cards.count == 1)
    }

    @Test func twoMeetingsThatAreNotStoredAreToldApart() {
        state("live", id: 0)
        model.take(card(1, .done, "One"))
        let first = model.serial
        state("done", id: 0)
        #expect(model.serial == first)
        state("live", id: 0, started: 900)
        #expect(model.serial != first && model.cards.isEmpty)
    }

    @Test func soundLevelsDoNotReloadThePages() {
        state("live")
        #expect(model.take("meeting.state", json(
            #"{"id":4,"state":"live","started":100,"title":"Plan","channels":{"them":true,"me":false}}"#)).isEmpty)
        #expect(model.channels.them == 1)
        #expect(model.take("meeting.state", json(#"{"id":4,"state":"paused","started":100,"title":"Plan"}"#)) == ["meetings"])
    }

    @Test func showsTheStateNovaGives() {
        state("live", more: #","mode":"notes_only","problem":"The call cannot be heard.","muted":true"#)
        #expect(model.isNotesOnly && model.problem == "The call cannot be heard." && model.muted == true)
        state("live", more: #","problem":"","muted":null"#)
        #expect(model.problem == nil && model.muted == nil)
        state("writing")
        #expect(model.notes == .writing)
        model.take("meeting.notes", json(#"{"meeting_id":4,"state":"ready","version":1}"#))
        #expect(model.notes == .ready)
        state("off")
        #expect(model.phase == .none && model.meeting == nil)
    }

    /// After a gap the whole state is read again: what is gone goes, what is new comes, the rest stays itself.
    @Test func knowsWhenNobodyTalksAndWhenItMayBeNoCall() {
        let model = MeetingModel(api: API(folder: DataFolder(url: URL(filePath: "/nowhere"))))
        model.take("meeting.state", json(#"{"id":4,"state":"offered","started":100,"sure":false}"#))
        #expect(model.now.sure == false && model.now.endsAt == nil)
        model.take("meeting.state", json(#"{"id":4,"state":"live","started":100,"sure":true,"ends_at":900}"#))
        #expect(model.now.endsAt == 900)
        model.take("meeting.state", json(#"{"id":4,"state":"live","started":100,"ends_at":null}"#))
        #expect(model.now.endsAt == nil)
    }

    @Test func aSearchNamesTheLineWithTheWords() throws {
        let reply = try API.decoder.decode(MeetingsReply.self, from: Data(#"""
            {"items":[{"id":3,"title":"Plan","match":{"line_id":8,"t":61,"speaker":"Maya","text":"The bank is late."}},
                      {"id":4,"title":"Bank","match":null}],"next":null}
            """#.utf8))
        #expect(reply.items[0].match?.lineId == Ref(8) && reply.items[0].match?.speaker == "Maya" && reply.items[1].match == nil)
    }

    @Test func readingEverythingAgainMendsAGap() throws {
        state("live")
        model.take(card(1, .done, "One", t: 1))
        model.take(card(2, .streaming, "Two ", t: 2))
        let kept = model.cards[1]
        let reply: LiveMeetingReply = try #require(MeetingModel.read(json(#"""
        {"id":4,"state":"live","started":100,"title":"Plan","meeting":{"id":4,"title":"Plan","started":100},
         "partial":{"them":"and then","me":""},
         "cards":[{"id":2,"run":1,"status":"done","text":"Two is done.","t":2},
                  {"id":3,"run":1,"status":"thinking","text":"","t":3},
                  {"id":5,"run":1,"status":"done","text":"Gone","t":4,"dismissed_at":9}]}
        """#)))
        model.take(reply)
        #expect(model.cards.map(\.id) == [Ref(2), Ref(3)])
        #expect(model.cards[0] === kept && kept.text.lead == "Two is done.")
        #expect(model.transcript.partial == ["them": "and then"])
    }

    @Test func anAnswerDoesNotGoBackwards() {
        let id = Ref("a1")
        model.take(MeetingAnswer(answerId: id, text: "They agreed", status: .streaming))
        model.take(MeetingAnswer(answerId: id, text: "They", status: .streaming))
        #expect(model.answers[id]?.text == "They agreed")
        model.take(MeetingAnswer(answerId: id, text: "They agreed on it.", status: .done))
        model.take(MeetingAnswer(answerId: id, text: "They agreed on", status: .streaming))
        #expect(model.answers[id]?.status == .done)
    }

    @Test func numbersStayNumbersInIds() throws {
        let data = try JSONEncoder().encode([Ref(7), Ref("k3"), Ref(id: "7")])
        #expect(String(decoding: data, as: UTF8.self) == #"[7,"k3",7]"#)
        #expect("\(Ref(7))" == "7")
    }
}

@Suite struct SpeakerTests {
    private func voice(_ id: Int, _ t0: Double, _ speaker: Int?) -> MeetingLine {
        MeetingLine(id: Ref(id), t0: t0, channel: "them", speakerId: speaker.map { Ref($0) }, text: "Words")
    }

    @Test func aCorrectionRenamesTheWholeMeeting() {
        let transcript = Transcript()
        transcript.take([voice(1, 1, 1), voice(2, 4, 2), voice(3, 8, 1)])
        transcript.take([Speaker(id: Ref(1), name: "Maya", sure: false, quote: "Thanks, Maya"), Speaker(id: Ref(2), name: "")])
        let names = { transcript.rows.map { transcript.speaker(of: $0.line)!.label } }
        #expect(names() == ["Maya", "Person 2", "Maya"])
        #expect(transcript.rows.map(\.startsTurn) == [true, true, true])
        #expect(transcript.speakers[Ref(1)]?.isGuess == true && transcript.speakers[Ref(2)]?.isGuess == false)
        transcript.rename(Ref(1), to: "Sam")
        #expect(names() == ["Sam", "Person 2", "Sam"] && transcript.speakers[Ref(1)]?.isGuess == false)
    }

    @Test func copiesTheWholeTalk() {
        let transcript = Transcript()
        transcript.take([line(1, 5, "me", "Hello."), line(2, 7, "me", "Shall we start?"), voice(3, 20, 1), line(4, 30, "screen", "A table"),
                         line(5, 40, "gap", "")])
        transcript.take([Speaker(id: Ref(1), name: "Maya", sure: false)])
        #expect(transcript.plain == """
        You, 0:05
        Hello.
        Shall we start?

        Perhaps Maya, 0:20
        Words

        On screen, 0:30
        A table

        (Not heard)
        """)
    }

    @Test func anAddressCanNameALine() {
        #expect(MeetingSpot(address: "12#8") == MeetingSpot(id: "12", line: Ref(8)) && MeetingSpot(address: "12").line == nil)
    }

    @Test func aLineWithoutAVoiceHasNoName() {
        #expect(Transcript().speaker(of: voice(1, 1, nil)) == nil)
    }

    @Test func namesComeAsEventsAndWhatWasShownIsKnown() {
        let model = MeetingModel(api: API(folder: DataFolder(url: URL(filePath: "/nowhere"))))
        model.take("meeting.state", json(#"{"id":4,"state":"live","started":100}"#))
        model.take("meeting.line", json(#"{"meeting_id":4,"line":{"id":1,"t0":3,"channel":"screen","text":"A table"}}"#))
        model.take("meeting.line", json(#"{"meeting_id":4,"line":{"id":2,"t0":5,"channel":"them","speaker_id":1,"text":"Look"}}"#))
        model.take("meeting.speakers", json(#"{"meeting_id":4,"speakers":[{"id":1,"name":"Maya","sure":true}]}"#))
        model.take("meeting.speakers", json(#"{"meeting_id":3,"speakers":[]}"#))
        #expect(model.transcript.speakers[Ref(1)]?.label == "Maya")
        #expect(model.transcript.isScreen(Ref(1)) && !model.transcript.isScreen(Ref(2)))
    }

    @Test func aWindowThatComesLateKnowsTheNotesAreReady() throws {
        let model = MeetingModel(api: API(folder: DataFolder(url: URL(filePath: "/nowhere"))))
        model.take(try #require(MeetingModel.read(json(
            #"{"id":4,"state":"done","started":100,"meeting":{"id":4,"started":100,"notes_state":"ready"}}"#)) as LiveMeetingReply?))
        #expect(model.phase == .done && model.notes == .ready)
        model.take(try #require(MeetingModel.read(json(
            #"{"id":5,"state":"live","started":200,"reading_screen":true,"meeting":{"id":5,"started":200,"notes_state":""}}"#)) as LiveMeetingReply?))
        #expect(model.notes == nil && model.now.readingScreen == true)
    }

    @Test func onlySpokenProofIsQuoted() {
        #expect(Speaker(id: Ref(1), name: "Maya", sure: false, source: "talk", quote: "Thanks, Maya").proof == "\u{201C}Thanks, Maya\u{201D}")
        #expect(Speaker(id: Ref(1), name: "Maya", sure: false, source: "calendar", quote: "The only guest").proof == "The only guest")
        #expect(Speaker(id: Ref(1), name: "Maya", sure: false, quote: "").proof == nil)
    }

    @Test func anOfferWithoutAnIdStartsEmpty() {
        let model = MeetingModel(api: API(folder: DataFolder(url: URL(filePath: "/nowhere"))))
        model.take("meeting.state", json(#"{"id":4,"state":"done","started":100,"title":"Old"}"#))
        model.take(card(1, .done, "One"))
        model.take("meeting.state", json(#"{"id":null,"state":"offered","title":"New"}"#))
        #expect(model.phase == .offered && model.cards.isEmpty && model.now.title == "New")
    }
}

@Suite struct TranscriptTests {
    @Test func lateLinesFindTheirPlaceAndTurnsFollow() {
        let transcript = Transcript()
        transcript.take([line(1, 1), line(3, 9), line(4, 12, "me")])
        #expect(transcript.rows.map(\.startsTurn) == [true, false, true])
        transcript.take([line(2, 5, "me")])
        #expect(transcript.rows.map(\.id) == [Ref(1), Ref(2), Ref(3), Ref(4)])
        #expect(transcript.rows.map(\.startsTurn) == [true, true, true, true])
        transcript.take([line(3, 9, "them", "Better words")])
        #expect(transcript.rows.count == 4 && transcript.rows[2].line.text == "Better words")
        #expect(transcript.time(of: Ref(3)) == 9)
    }

    @Test func aPauseNamesTheSpeakerAgain() {
        let transcript = Transcript()
        transcript.take([line(1, 1), line(2, 90)])
        #expect(transcript.rows[1].startsTurn)
    }

    /// Two hours of talk: 2,400 lines, one at a time, with words arriving between them.
    @Test func twoHoursStayFast() {
        let transcript = Transcript(), clock = ContinuousClock()
        let time = clock.measure {
            for i in 1...2400 {
                transcript.setPartial("And so we", channel: "them")
                transcript.take([line(i, Double(i) * 3, i % 3 == 0 ? "me" : "them")])
            }
        }
        #expect(transcript.rows.count == 2400)
        #expect(time / 2400 < .milliseconds(4), "\(time / 2400) a line")
    }

    /// The same meeting on screen: a new line and new unfinished words are laid out well within a frame or two.
    @Test func twoHoursStaySmoothOnScreen() async throws {
        let transcript = Transcript()
        let words = "We would need the signed copy before the holidays, otherwise our finance team cannot pay."
        transcript.take((1...2400).map { line($0, Double($0) * 3, $0 % 3 == 0 ? "me" : "them", words) })
        let view = NSHostingView(rootView: TranscriptList(transcript: transcript, target: .constant(nil)))
        let window = NSWindow(contentRect: CGRect(x: 0, y: 0, width: 400, height: 560), styleMask: [.borderless],
                              backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.contentView = view
        view.layoutSubtreeIfNeeded()
        var times: [Duration] = []
        for i in 2401...2460 {
            let time = ContinuousClock().measure {
                transcript.setPartial("And so we \(i)", channel: "them")
                transcript.take([line(i, Double(i) * 3, "them", words)])
                view.layoutSubtreeIfNeeded()
                view.displayIfNeeded()
            }
            times.append(time)
            await Task.yield()
        }
        times.sort()
        print("transcript on screen: middle \(times[30]), slowest \(times[59])")
        #expect(times[30] < .milliseconds(33), "\(times[30])")
    }
}

@Suite struct MeetingPlaceTests {
    private let screen = CGRect(x: 0, y: 60, width: 1280, height: 700)

    @Test func startsAtTheTopRight() {
        let frame = MeetingPlace().frame(margin: 20, visible: screen)
        #expect(frame.maxX - 20 == screen.maxX - 12 && frame.maxY - 20 == screen.maxY - 12)
    }

    @Test(arguments: [CGRect(x: 20, y: 80, width: 400, height: 300), CGRect(x: 800, y: 300, width: 400, height: 300),
                      CGRect(x: 100, y: 420, width: 400, height: 300)])
    func comesBackToWhereItWasDropped(_ glass: CGRect) {
        let place = MeetingPlace().dropped(glass: glass, visible: screen)
        let frame = place.frame(margin: 20, visible: screen)
        let x = place.atRight ? frame.maxX - 20 - glass.width : frame.minX + 20
        let y = place.atBottom ? frame.minY + 20 : frame.maxY - 20 - glass.height
        #expect(abs(x - glass.minX) <= MeetingPlace.snap && abs(y - glass.minY) <= MeetingPlace.snap)
        #expect(place.dropped(glass: CGRect(origin: CGPoint(x: x, y: y), size: glass.size), visible: screen) == place)
    }

    @Test func opensBesideTheMascot() {
        let visible = CGRect(x: 0, y: 0, width: 1500, height: 960)
        func glass(_ mascot: CGRect) -> CGRect {
            let place = MeetingPlace().beside(mascot, visible: visible), frame = place.frame(margin: 0, visible: visible)
            let size = CGSize(width: place.width, height: 300)
            return CGRect(x: place.atRight ? frame.maxX - size.width : frame.minX,
                          y: place.atBottom ? frame.minY : frame.maxY - size.height, width: size.width, height: size.height)
        }
        for mascot in [CGRect(x: 700, y: 850, width: 80, height: 92), CGRect(x: 1380, y: 600, width: 80, height: 92),
                       CGRect(x: 30, y: 40, width: 80, height: 92)] {
            let glass = glass(mascot)
            #expect(visible.contains(glass) && !glass.intersects(mascot))
            #expect(min(abs(glass.minX - mascot.maxX), abs(glass.maxX - mascot.minX)) == 12)
        }
        // The user's own place wins, and a small screen has no room beside it.
        let chosen = MeetingPlace().dropped(glass: CGRect(x: 100, y: 100, width: 400, height: 300), visible: visible)
        #expect(chosen.beside(CGRect(x: 700, y: 850, width: 80, height: 92), visible: visible) == chosen)
        let small = CGRect(x: 0, y: 0, width: 700, height: 500)
        #expect(MeetingPlace().beside(CGRect(x: 310, y: 400, width: 80, height: 92), visible: small) == MeetingPlace())
    }

    @Test func theOfferStaysClearOfTheMascot() {
        let visible = CGRect(x: 0, y: 0, width: 1500, height: 960), size = CGSize(width: 600, height: 150)
        for mascot in [CGRect(x: 700, y: 870, width: 80, height: 92), CGRect(x: 10, y: 20, width: 80, height: 92),
                       CGRect(x: 1410, y: 500, width: 80, height: 92)] {
            let frame = MeetingPlace.offer(size: size, mascot: mascot, visible: visible)
            #expect(visible.contains(frame) && !frame.intersects(mascot))
        }
        #expect(MeetingPlace.offer(size: size, mascot: nil, visible: visible).maxY == visible.maxY)
    }

    @Test func fitsASmallScreen() {
        var place = MeetingPlace()
        (place.width, place.height, place.x) = (2000, 5000, 9000)
        let small = CGRect(x: 0, y: 0, width: 600, height: 400)
        #expect(place.widest(visible: small) == 576 && place.tallest(visible: small) == 376)
        #expect(place.frame(margin: 0, visible: small).maxX >= 60)
    }

    @Test func everyDisplayIsRememberedApart() throws {
        let url = FileManager.default.temporaryDirectory.appending(path: "\(UUID()).json")
        defer { try? FileManager.default.removeItem(at: url) }
        var places = MeetingPlaces()
        places.screens = ["Built-in": MeetingPlace(atRight: false), "Studio": MeetingPlace(width: 500)]
        (places.last, places.textScale) = ("Studio", 1.2)
        places.save(url)
        #expect(MeetingPlaces.load(url) == places)
        #expect(MeetingPlaces.load(URL(filePath: "/nowhere.json")) == MeetingPlaces())
    }
}

@Suite struct FollowTests {
    @Test func theFirstSentenceNeverLeavesTheView() {
        #expect(Follow.offset(content: 900, viewport: 400, newestTop: 600) == 500)
        #expect(Follow.offset(content: 1400, viewport: 400, newestTop: 600) == 600)
        #expect(Follow.offset(content: 200, viewport: 400, newestTop: 0) == 0)
    }

    @Test func onlyAPressTakesTheViewFromAReader() {
        #expect(Follow.takes(isAsked: true, isAtEnd: false, isHovered: true, lastAnswer: (50, 1)))
        #expect(!Follow.takes(isAsked: false, isAtEnd: true, isHovered: true, lastAnswer: nil))
        #expect(!Follow.takes(isAsked: false, isAtEnd: true, isHovered: false, lastAnswer: (20, 5)))
        #expect(Follow.takes(isAsked: false, isAtEnd: true, isHovered: false, lastAnswer: (20, 20)))
    }
}

@Suite struct NotesTests {
    private let notes = NotesBody(json(#"""
    {"title":"Launch","summary_line":"Thursday.","summary":"We launch on Thursday.","later":{"kept":true},
     "topics":[{"title":"Bank","points":[{"text":"Test account today","lines":[3],"quote":"today"},{"text":"Old","lines":[]}]}],
     "decisions":[{"text":"Thursday","lines":[7]}],"questions":["Who calls?"],"still_open":[],
     "my_notes":[{"text":"call the bank","t":12}]}
    """#))

    @Test func readsEveryPart() {
        #expect(notes.topics.first?.points.map(\.text) == ["Test account today", "Old"])
        #expect(notes.decisions.first?.lines == [Ref(7)])
        #expect(notes.questions.map(\.text) == ["Who calls?"] && notes.mine.first?.t == 12)
    }

    @Test func anEditKeepsWhatThisAppDoesNotKnow() throws {
        var next = notes
        next.set("Friday", at: try #require(notes.decisions.first).path)
        next.set("Maya calls", at: try #require(notes.questions.first).path)
        next.set(" ", at: notes.topics[0].points[1].path)
        next = next.cleaned
        #expect(next.decisions.first?.text == "Friday" && next.decisions.first?.lines == [Ref(7)])
        #expect(next.questions.first?.text == "Maya calls" && next.topics[0].points.count == 1)
        #expect(next.raw["later"]?["kept"]?.bool == true)
        next.set("nowhere", at: [.key("topics"), .index(9), .key("title")])
        #expect(next.topics.count == 1)
    }

    @Test func readsAsText() {
        let notes = NotesBody(json(#"{"summary":"All set.","decisions":[{"text":"Launch on Thursday"}],"topics":[]}"#))
        #expect(notes.blocks == [.paragraph("All set."), .heading("Decisions"), .item(marker: "\u{2022}", text: "Launch on Thursday")])
    }

    @Test func copiesAsMarkdown() {
        let actions = [MeetingAction(id: Ref(1), text: "Send the draft", mine: true),
                       MeetingAction(id: Ref(2), text: "Not this", state: "no")]
        let text = notes.markdown(meeting: Meeting(id: Ref(1)), actions: actions, marks: [])
        #expect(text.hasPrefix("# Launch\n") && text.contains("## Actions\n\n- Send the draft, me\n"))
        #expect(!text.contains("Not this") && !text.contains("Still open") && text.contains("- call the bank"))
    }
}

@Suite struct MeetingWordsTests {
    @Test func timesReadAsOnAClock() {
        #expect(Say.clock(seconds: 247) == "4:07" && Say.clock(seconds: 3750) == "1:02:30")
        #expect(Say.length(20) == "Under a minute" && Say.length(2700) == "45 min" && Say.length(4800) == "1 h 20 min")
        #expect(Say.due(.string("when the bank answers")) == "when the bank answers" && Say.due(nil).isEmpty)
    }
}

@Suite struct MeetingBriefTests {
    private static let event = json("""
        {"brief": {"key": "a@1", "title": "Website launch", "starts": 1000, "people": ["Sam", "Maya"], "link": "https://example.com/join",
         "state": "ready", "about": {"text": "The date", "sources": [1, 9]}, "who": [{"name": "Maya", "text": "leads", "sources": [2]}],
         "left": [], "open": [{"text": "The list", "sources": [2]}], "ready": [], "line": "", "missing": ["Slack could not be read"],
         "sources": [{"n": 1, "kind": "event", "title": "Website launch", "link": "", "meeting_id": null},
                     {"n": 2, "kind": "meeting", "title": "Last time", "link": "", "meeting_id": 4}]}}
        """)

    @Test func theCardComesAndGoes() throws {
        let model = MeetingModel(api: API(folder: DataFolder(url: URL(filePath: "/nowhere"))))
        #expect(model.take("meeting.brief", Self.event).isEmpty)
        let brief = try #require(model.brief)
        #expect(brief.guests == "Sam, Maya" && brief.joins?.host() == "example.com" && brief.who?.first?.name == "Maya")
        #expect(brief.sources(of: try #require(brief.about)).map(\.n) == [1])       // one it does not know is left out
        #expect(brief.sources(of: try #require(brief.open?.first)).first?.meetingId == Ref(4))
        #expect(model.phase == .none)
        model.take("meeting.brief", json(#"{"brief": null}"#))
        #expect(model.brief == nil)
    }

    @Test func aWindowThatComesLateSeesTheCard() throws {
        let model = MeetingModel(api: API(folder: DataFolder(url: URL(filePath: "/nowhere"))))
        let off = #"{"meeting": null, "state": "off", "cards": [], "speakers": [], "partial": {}, "brief": "#
        let there = String(decoding: try JSONEncoder().encode(Self.event["brief"]!), as: UTF8.self)
        model.take(try API.decoder.decode(LiveMeetingReply.self, from: Data((off + there + "}").utf8)))
        #expect(model.brief?.key == "a@1")
        model.take(try API.decoder.decode(LiveMeetingReply.self, from: Data((off + "null}").utf8)))
        #expect(model.brief == nil)
    }

    @Test func onlyWebAddressesOpen() {
        #expect(MeetingComing.address("https://example.com/a") != nil)
        for bad in ["file:///etc/hosts", "javascript:alert(1)", "shortcuts://run", "", nil] { #expect(MeetingComing.address(bad) == nil) }
    }

    @Test func saysHowLongUntilItStarts() {
        let now = Date(timeIntervalSince1970: 1_790_000_000)
        #expect(Say.until(1_790_000_290, now: now) == "In 5 minutes" && Say.until(1_790_000_030, now: now) == "In 1 minute")
        #expect(Say.until(1_789_999_990, now: now) == "Now")
        #expect(Say.until(1_790_000_000 + 86400, now: now).hasPrefix("Tomorrow, "))
    }

    @Test func anAnswerCanRestOnAnEarlierMeeting() throws {
        let card = try API.decoder.decode(MeetingCard.self, from: Data(
            #"{"id": 1, "sources": [{"title": "Budget", "url": "", "meeting_id": 4}]}"#.utf8))
        #expect(card.sources?.first?.meetingId == Ref(4))
    }
}

@Suite struct MeetingWindowTests {
    @Test func neverTakesTheKeyboardByItself() {
        let window = MeetingWindow(title: "Test", size: CGSize(width: 300, height: 200))
        let box = NSView(frame: CGRect(x: 0, y: 0, width: 300, height: 200))
        let field = NSTextField(frame: CGRect(x: 20, y: 20, width: 200, height: 24))
        let label = NSTextField(labelWithString: "Only to read")
        label.frame = CGRect(x: 20, y: 100, width: 200, height: 24)
        box.addSubview(field)
        box.addSubview(label)
        window.contentView = box
        #expect(!window.canBecomeKey && !window.canBecomeMain && window.styleMask.contains(.nonactivatingPanel))
        #expect(window.wantsKeyboard(at: CGPoint(x: 60, y: 30)))
        #expect(!window.wantsKeyboard(at: CGPoint(x: 60, y: 110)) && !window.wantsKeyboard(at: CGPoint(x: 280, y: 190)))
    }

    @Test func takesTheMouseOnlyOverTheGlass() {
        let window = MeetingWindow(title: "Test", size: CGSize(width: 300, height: 200))
        var changes: [Bool] = []
        let reach = GlassReach(window, glass: { CGRect(x: 100, y: 0, width: 100, height: 50) }, isHeld: { false },
                               changed: { changes.append($0) })
        let frame = window.frame
        reach.look(at: CGPoint(x: frame.minX + 20, y: frame.maxY - 20))
        #expect(window.ignoresMouseEvents)
        reach.look(at: CGPoint(x: frame.minX + 150, y: frame.maxY - 20))
        #expect(!window.ignoresMouseEvents)
        reach.look(at: CGPoint(x: frame.minX + 150, y: frame.maxY - 150))
        #expect(window.ignoresMouseEvents && changes == [true, false])
        reach.reset()
    }
}
