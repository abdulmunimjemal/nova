import SwiftUI

/// Development only (`--gallery --scene NAME`): the meeting windows over a made-up call, without a server but for found.
///
///     call, offer, brief      the whole screen with the window where it opens
///     briefs          the card before a meeting: full, with little, with nothing, in Arabic, over a page, a film and a photo
///     over, offers     the panel, the pill and the offer over a page, a film and a photo
///     help, hover, states, tabs, people, languages, large, contrast, solid, pills      every state side by side
///     found           the search of the meetings and the versions of the newest one's notes, from the server
struct MeetingGallery: View {
    let scene: String

    var body: some View {
        ZStack {
            FakeCall()
            switch scene {
            case "call": window(.answered)
            case "over": over
            case "offers": offers
            case "offer": OfferView(meeting: MeetingSample.model(.offered)).padding(.top, 24)
            case "brief": MeetingBriefCard(brief: MeetingSample.brief()).padding(.top, 24)
            case "briefs": briefs
            case "help": row([.empty, .thinking, .streaming, .answered])
            case "hover": row([.answered, .arabic, .full], pointed: true)
            case "states": row([.checking, .failed, .notesOnly, .quiet])
            case "tabs": row([.transcript, .marks, .full, .paused])
            case "people": row([.people, .screen, .screenAnswer])
            case "languages": row([.arabic, .chinese, .arabicTranscript])
            case "large": row([.answered, .transcript, .marks], textScale: 1.45)
            case "pills": pills
            case "contrast": row([.streaming, .answered, .transcript]).environment(\._colorSchemeContrast, .increased)
            case "solid": row([.answered, .transcript, .full]).environment(\.isSolid, true)
            case "found": FoundAndVersions()
            default: Text("No scene named \(scene)")
            }
        }
        .ignoresSafeArea()
    }

    private var over: some View {
        HStack(spacing: 0) {
            ForEach(Backdrop.allCases, id: \.self) { backdrop in
                VStack(spacing: 0) {
                    window(.answered)
                    MeetingView(meeting: MeetingSample.model(.listening), state: closed(MeetingSample.state(.listening), .listening))
                        .frame(height: 90)
                }
                .background(backdrop).clipped()
            }
        }
    }

    private var briefs: some View {
        HStack(spacing: 0) {
            ForEach(Array(zip(Backdrop.allCases, ["full", "little", "nothing"])), id: \.1) { backdrop, name in
                VStack(spacing: 0) {
                    MeetingBriefCard(brief: MeetingSample.brief(name))
                    if name != "full" { MeetingBriefCard(brief: MeetingSample.brief(name == "little" ? "arabic" : "failed")) }
                }
                .background(backdrop).clipped()
            }
        }
    }

    private var offers: some View {
        VStack(spacing: 0) {
            ForEach(Backdrop.allCases, id: \.self) { backdrop in
                HStack(spacing: 0) {
                    OfferView(meeting: MeetingSample.model(.offered))
                    OfferView(meeting: MeetingSample.model(.unsure))
                }
                .background(backdrop).clipped()
            }
        }
    }

    private func window(_ sample: MeetingSample, textScale: CGFloat = 1, pointed: Bool = false) -> some View {
        let model = MeetingSample.model(sample), state = MeetingSample.state(sample)
        if pointed { state.pointed = model.newest?.id }
        state.textScale = textScale
        return MeetingView(meeting: model, state: state)
    }

    private func row(_ samples: [MeetingSample], textScale: CGFloat = 1, pointed: Bool = false) -> some View {
        HStack(alignment: .top, spacing: 0) {
            ForEach(samples, id: \.self) { window($0, textScale: textScale, pointed: pointed).frame(width: 440) }
        }
        .frame(maxHeight: .infinity, alignment: .top)
    }

    private var pills: some View {
        LazyVGrid(columns: [GridItem(.fixed(440)), GridItem(.fixed(440)), GridItem(.fixed(440))], spacing: 0) {
            ForEach(MeetingSample.pills, id: \.self) { sample in
                let state = MeetingSample.state(sample)
                MeetingView(meeting: MeetingSample.model(sample), state: closed(state, sample)).frame(height: 190)
            }
        }
    }

    private func closed(_ state: MeetingState, _ sample: MeetingSample) -> MeetingState {
        state.isOpen = false
        if sample == .unseen { state.unseen = [Ref(1), Ref(2)] }
        return state
    }
}

/// Two places that only clicks and typing reach.
private struct FoundAndVersions: View {
    @ViewState private var model = AppModel(folder: .current)
    @ViewState private var router = Router()

    var body: some View {
        HStack(spacing: 0) {
            NavigationStack { MeetingsPage(model: model, router: router, showPanel: {}, search: "bank") }
                .padding(.top, 48).frame(width: 760)
            Loading(model: model, areas: []) { try await $0.get("meetings", ["limit": "1"]) as MeetingsReply } content: { reply in
                if let meeting = reply.items.first {
                    SidePanelView(panel: SidePanel("Versions of the notes", detail: meeting.name) {
                        NotesVersions(model: model, path: "meetings/\(meeting.id)", newest: 2, done: {}, chosen: 1)
                    }, close: {})
                }
            }
        }
        .background(Palette.bg).font(.body(13.5)).foregroundStyle(Palette.ink).tint(Palette.accent).environment(router)
        .onAppear { router.page = .meetings; router.pageWidth = 760; model.start() }
    }
}

/// People on a call, half light and half dark, to see the glass over both.
private struct FakeCall: View {
    var body: some View {
        GeometryReader { space in
            let columns = space.size.width > 1800 ? 4 : 3
            VStack(spacing: 10) {
                ForEach(0..<3) { row in
                    HStack(spacing: 10) {
                        ForEach(0..<columns, id: \.self) { column in
                            let hue = Double((row * columns + column * 5) % 11) / 11
                            RoundedRectangle(cornerRadius: 14)
                                .fill(LinearGradient(colors: [Color(hue: hue, saturation: 0.35, brightness: column % 2 == 0 ? 0.92 : 0.4),
                                                              Color(hue: hue + 0.08, saturation: 0.5, brightness: column % 2 == 0 ? 0.7 : 0.22)],
                                                     startPoint: .top, endPoint: .bottom))
                                .overlay { Circle().fill(.white.opacity(0.35)).frame(width: 110) }
                                .overlay(alignment: .bottomLeading) {
                                    Text(["Maya", "Alex", "Sam"][(row + column) % 3]).foregroundStyle(.white).padding(12)
                                }
                        }
                    }
                }
            }
            .padding(14).background(Color(white: 0.1))
        }
    }
}

/// Made-up meetings, put together from the same events the engine sends.
enum MeetingSample: Hashable {
    case offered, unsure, quiet, empty, thinking, streaming, answered, checking, failed, notesOnly, ending, transcript, marks, full, paused
    case arabic, chinese, arabicTranscript
    case people, screen, screenAnswer
    case listening, muted, reading, unseen, peek, arabicPeek, problem, writing, ready, notesFailed

    static let pills: [MeetingSample] = [.listening, .muted, .reading, .quiet, .thinking, .unseen, .paused, .problem, .ending, .writing,
                                         .ready, .notesFailed, .peek, .arabicPeek]

    static func state(_ sample: MeetingSample) -> MeetingState {
        let state = MeetingState()
        state.tab = switch sample { case .transcript, .arabicTranscript, .people, .screen: .transcript; case .marks: .notes; default: .help }
        state.maxHeight = 620
        if sample == .peek || sample == .arabicPeek { state.peek = model(sample).newest }
        return state
    }

    static func brief(_ name: String = "full") -> MeetingBrief {
        let starts = Date.now.timeIntervalSince1970 + 300
        var brief = MeetingBrief(key: name, title: "Website launch", starts: starts, people: ["Sam", "Maya", "Alex"].map(Person.init),
                                 link: "https://example.com/join", sources: [
            .init(n: 1, kind: "event", label: "Invitation", title: "Website launch"),
            .init(n: 2, kind: "meeting", label: "Meeting", title: "Website launch", meetingId: Ref(1)),
            .init(n: 3, kind: "mail", label: "Gmail (work)", title: "Your test account", link: "https://example.com/mail"),
            .init(n: 4, kind: "page", label: "Nova's pages", title: "Website launch plan")])
        switch name {
        case "nothing": brief.line = "Nothing was found about this meeting beyond the invitation."
        case "failed": (brief.line, brief.link) = ("The brief could not be written. The model could not be reached.", nil)
        case "arabic":
            (brief.title, brief.people) = ("إطلاق الموقع", [Person("Maya")])
            brief.about = .init(text: "الاتفاق على موعد الإطلاق ومن يكتب إلى العملاء.", sources: [1])
            brief.open = [.init(text: "وعدتَ Maya بتقدير لصفحة الدفع.", sources: [2])]
        case "little":
            brief.about = .init(text: "Agree on the launch date.", sources: [1])
            brief.missing = ["Slack could not be read: the token no longer works."]
        default:
            brief.about = .init(text: "Agree on the launch date and who writes to the customers.", sources: [1])
            brief.open = [.init(text: "You promised Maya an estimate for the payment page.", sources: [2, 4]),
                          .init(text: "The bank has not sent the test account yet; they wrote that it comes this week.", sources: [3])]
            brief.ready = [.init(text: "How many days the payment page still needs, and what it depends on.", sources: [2, 3])]
            brief.left = [.init(text: "The landing page goes live before the launch date is fixed.", sources: [2])]
            brief.who = [.init(name: "Alex", text: "built the landing page and waits for your payment page.", sources: [4])]
            brief.missing = ["Slack could not be read: the token no longer works."]
        }
        return brief
    }

    static func model(_ sample: MeetingSample) -> MeetingModel {
        let model = MeetingModel(api: API(folder: DataFolder(url: URL(filePath: "/nowhere"))))
        func send(_ kind: String, _ data: JSONValue) { model.take(kind, data) }
        func card(_ id: Int, _ kind: String, _ question: String, _ text: String, _ status: String = "done",
                  origin: String = "press", more: [String: JSONValue] = [:]) {
            var body: [String: JSONValue] = ["id": .number(Double(id)), "run": .number(Double(id)), "kind": .string(kind),
                "origin": .string(origin), "question": .string(question), "text": .string(text), "status": .string(status),
                "t": .number(Double(id * 60)), "lines": .array([.number(3)])]
            body.merge(more) { $1 }
            send("meeting.card", .object(body))
        }
        let state = switch sample {
        case .offered, .unsure: "offered"; case .paused: "paused"; case .ending: "ending"; case .writing: "writing"
        case .ready, .notesFailed: "done"; default: "live"
        }
        let isArabic = [.arabic, .arabicTranscript, .arabicPeek].contains(sample)
        send("meeting.state", [
            "id": .number(7), "state": .string(state), "app": "Meet",
            "title": .string(isArabic ? "مراجعة العقد" : sample == .chinese ? "合同评审" : "Contract review with Maya"),
            "started": .number(Date.now.timeIntervalSince1970 - 761), "mode": sample == .notesOnly ? "notes_only" : "help",
            "channels": ["them": .bool(sample != .muted), "me": false], "muted": .bool(sample == .muted),
            "reading_screen": .bool(sample == .screenAnswer || sample == .reading),
            "sure": .bool(sample != .unsure), "note": sample == .unsure
                ? "Is this a call? Nova cannot tell, and will remember your answer." : "",
            "ends_at": sample == .quiet ? .number(Date.now.timeIntervalSince1970 + 120) : .null,
            "problem": sample == .problem ? "The call's sound stopped" : "",
            "consent_text": "I use an assistant that turns this call into text on my computer. Is that all right with everyone?"])
        if [.writing, .ready, .notesFailed].contains(sample) {
            send("meeting.notes", ["meeting_id": .number(7), "state": sample == .ready ? "ready" : sample == .writing ? "writing" : "failed"])
        }
        func say(_ lines: [(Double, String, String, String)]) {
            for (index, line) in lines.enumerated() {
                send("meeting.line", ["meeting_id": .number(7), "line": ["id": .number(Double(index + 1)), "t0": .number(line.0),
                    "t1": .number(line.0 + 6), "channel": .string(line.1), "speaker": .string(line.2), "text": .string(line.3)]])
            }
        }
        if [.people, .screen, .screenAnswer].contains(sample) {
            let lines: [(Double, String, Double?, String)] = [
                (12, "them", 1, "Good morning. Shall we start with the contract dates?"), (19, "me", nil, "Yes, I have the last draft open."),
                (27, "them", 2, "Can you commit to the fifth of January for the first delivery?"),
                (40, "screen", nil, "A table of three deliveries. The first is on 5 January for 12,000 dollars, the last on 2 March."),
                (52, "them", 3, "Alex, is the notice period still thirty days?"), (60, "them", 2, "Sixty would be better for our side.")]
            for (index, line) in (sample == .screen ? Array(lines.dropFirst(2)) : lines).enumerated() {
                send("meeting.line", ["meeting_id": .number(7), "line": ["id": .number(Double(index + 1)), "t0": .number(line.0),
                    "channel": .string(line.1), "speaker_id": line.2.map(JSONValue.number) ?? .null, "text": .string(line.3)]])
            }
            send("meeting.speakers", ["meeting_id": .number(7), "speakers": .array([
                ["id": .number(1), "name": "Maya", "sure": true], ["id": .number(2), "name": "Alex", "sure": false, "quote": "Alex, is the notice period still thirty days?"],
                ["id": .number(3), "name": ""]])])
        } else if isArabic {
            say([(12, "them", "", "صباح الخير، هل يمكننا البدء بمراجعة العقد؟"), (21, "me", "", "نعم، المسودة الأخيرة جاهزة لديّ."),
                 (34, "them", "", "هل تستطيعون الالتزام بيوم الخامس من يناير؟"), (48, "me", "", "أحتاج إلى موافقة Alex أولاً.")])
        } else {
            say([(12, "them", "", "Good morning. Shall we start with the contract dates?"), (19, "me", "", "Yes, I have the last draft open."),
                 (27, "them", "", "Can you commit to the fifth of January for the first delivery?"),
                 (35, "them", "", "We would need the signed copy before the holidays, otherwise our finance team cannot release the first payment."),
                 (52, "me", "", "That should work. Let me check one thing with Alex."), (71, "gap", "", "Not heard for 12 seconds"),
                 (84, "them", "", "Sure, take your time. The other open point is the notice period."),
                 (96, "room", "", "Do you want some coffee?"), (102, "me", "", "In a minute, thanks.")])
            send("meeting.partial", ["meeting_id": .number(7), "channel": "them", "text": "Sixty days would be fine for us if the"])
        }
        let question = "Can you commit to the fifth of January for the first delivery?"
        let words = "Yes, the fifth works if we have the signed contract by the nineteenth. The last draft says the twelfth, so "
            + "ask them to change the date in section four. If signing slips, offer the eighth."
        switch sample {
        case .thinking: card(1, "say", question, "", "thinking")
        case .streaming:
            card(1, "catch_up", "", "They agreed on the price.\n- Delivery date is still open\n- Maya waits for your answer on the notice period")
            card(2, "say", question, "Yes, the fifth works if we have the signed contract by the nineteenth. The last draft says the tw", "streaming")
        case .answered, .unseen:
            card(1, "catch_up", "", "They agreed on the price.\n- Delivery date is still open\n- Maya waits for your answer on the notice period")
            card(2, "say", question, words)
        case .checking:
            card(1, "explain", "What is a step-in right?", "It lets the customer take over the work if the supplier fails. The draft has it in section nine.", "checking")
            card(2, "ask", "What notice period is usual here?", "Thirty to ninety days is common. Sixty is in the middle, so you can agree to it.", more:
                ["sources": .array([["title": "Notice periods explained", "url": "https://www.example.com/a"], ["title": "Contract guide", "url": "https://docs.example.org/b"]]), "pinned": true])
        case .failed:
            card(1, "say", question, "", "failed", more: ["error": "The model did not answer in time."])
            card(2, "ask", "Compare the two drafts", "", "failed", more: ["error": "This meeting has reached the cost limit you set.", "error_code": "cost"])
        case .full:
            for id in 1...9 { card(id, "say", "Question number \(id) about the delivery plan?", words) }
        case .marks:
            for text in ["Ask Alex about the notice period", "Maya: finance closes on the 20th", "اسأل عن موعد التسليم"] {
                model.preview(mark: MeetingMark(id: nil, t: Double(text.count * 20), text: text))
            }
        case .arabic, .arabicPeek:
            card(1, "say", "هل تستطيعون الالتزام بيوم الخامس من يناير؟",
                 "نعم، يناسبنا الخامس من يناير إذا وصلنا العقد الموقّع قبل التاسع عشر. المسودة الأخيرة تذكر الثاني عشر، فاطلب منهم تعديل التاريخ في البند 4.",
                 origin: sample == .arabicPeek ? "auto" : "press")
        case .screenAnswer:
            card(1, "ask", "How much is the first delivery?", "Twelve thousand dollars, on the fifth of January. The last one is on the second of March.",
                 more: ["lines": .array([.number(4)])])
        case .chinese: card(1, "say", "你们能保证一月五号交付吗？", "可以，只要我们在十九号之前收到签好的合同。上一稿写的是十二号，请他们修改第四条的日期。")
        case .peek: card(1, "say", question, words, origin: "auto")
        case .problem, .offered, .unsure, .quiet, .empty, .notesOnly, .ending, .paused, .transcript, .arabicTranscript, .people, .screen, .listening, .muted, .reading,
             .writing, .ready, .notesFailed: break
        }
        return model
    }
}

extension MeetingModel {
    func preview(mark: MeetingMark) { keep(mark) }
}
