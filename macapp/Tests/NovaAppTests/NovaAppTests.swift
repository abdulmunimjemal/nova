import Foundation
import Testing
@testable import NovaApp

@Suite struct MomentTests {
    @Test func theStepWaitingForAYesComesFirst() {
        let steps = [Step(text: "Open Mail", status: "done"), Step(text: "Send it", status: "waiting"),
                     Step(text: "Close Mail", status: "todo")]
        var moment = Moment(mood: .acting)
        moment.task = LiveTask(id: "1", title: "Reply to Alex", steps: steps)
        #expect(moment.task?.current?.text == "Send it")
        #expect(moment.isWaitingForYes && moment.canStop)
        #expect(moment.sentence == "Waiting for your yes")
    }

    @Test func aProblemShowsAtRestButNeverHidesWork() {
        var moment = Moment(alarm: "No answer from the model.")
        #expect(moment.word == "Problem")
        moment.enter(.listening)
        #expect(moment.word == "Listening")
    }

    @Test func restingForgetsTheTask() {
        var moment = Moment(mood: .acting)
        moment.task = LiveTask(id: "1", title: "Reply to Alex", steps: [])
        moment.enter(.speaking)
        #expect(moment.task != nil)
        moment.enter(.sleeping)
        #expect(moment.task == nil && !moment.canStop)
    }
}

@Suite struct PrefWordsTests {
    private func item(_ label: String, help: String = "", choices: [String]? = nil) -> Prefs.Item {
        Prefs.Item(key: "a.b", label: label, help: help, kind: "text", value: .null, choices: choices)
    }

    @Test func namesMadeFromKeysReadWell() {
        #expect(item("Mcp mode").title == "MCP mode")
        #expect(item("Fast model model").title == "Fast model")
        #expect(item("Speech decide (minutes) words").title == "Speech decide minimum words")
        #expect(item("Speech decide max per (minutes)").title == "Speech decide max per minute")
        #expect(item("Tasks kept").title == "Tasks kept")
    }

    @Test func theHelpNamesChoicesAsTheMenuDoes() {
        let item = item("Simple things", help: "live: done at once. off: never.", choices: ["off", "live"])
        #expect(item.explanation == "Live: done at once. Off: never.")
        #expect(Prefs.Item.word("keep_updated") == "Keep updated")
    }
}

@Suite struct PipeTests {
    @Test func readsTheOverlayProtocol() {
        let line = Data(#"{"state":"acting","level":0.4,"caption":"","mode":"active","new":1}"#.utf8)
        #expect(EnginePipe.parse(line) == [.mood(.acting), .level(0.4), .caption(""), .mode(active: true)])
        #expect(EnginePipe.parse(Data("not json".utf8)).isEmpty)
        #expect(EnginePipe.parse(Data(#"{"quit":true}"#.utf8)) == [.quit])
    }
}

@Suite struct APITests {
    @Test func escapesNamesAndQueries() {
        let url = API.url(port: 5000, path: "skills/weekly plan", query: ["q": "a+b & c"])
        #expect(url?.absoluteString == "http://127.0.0.1:5000/api/skills/weekly%20plan?q=a%2Bb%20%26%20c")
    }

    @Test func wholeNumbersStayWhole() throws {
        let data = try JSONEncoder().encode(JSONValue.array([.number(45), .number(0.6), .bool(true)]))
        #expect(String(decoding: data, as: UTF8.self) == "[45,0.6,true]")
    }

    @Test func readsTheConnectionAndNothingWhenItIsMissing() throws {
        let url = URL.temporaryDirectory.appending(path: "nova-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: url) }
        let folder = DataFolder(url: url)
        #expect(folder.connection() == nil)
        try "4711\n".write(to: folder.file("ui.port"), atomically: true, encoding: .utf8)
        try "sample".write(to: folder.file("ui.token"), atomically: true, encoding: .utf8)
        #expect(folder.connection()?.port == 4711)
    }
}

@Suite struct ProseTests {
    @Test func laysOutTheBrief() {
        let text = "Good morning, Sam.\n\nToday\n- 10:00 Stand-up\n\nAll calm."
        #expect(Prose.brief(text) == [.paragraph("Good morning, Sam."), .heading("Today"),
                                      .item(marker: "\u{2022}", text: "10:00 Stand-up"), .paragraph("All calm.")])
    }

    @Test func dropsFrontMatterAndKeepsNumbers() {
        let text = "---\nname: x\n---\n\n# Steps\n1. Open it\n   then wait\n\n```\na\nb\n```"
        #expect(Prose.markdown(text) == [.heading("Steps"), .item(marker: "1.", text: "Open it"),
                                         .paragraph("then wait"), .code("a\nb")])
    }
}

@Suite struct PlaceTests {
    private let main = MascotPlace.Screen(id: 1, name: "Built-in", frame: CGRect(x: 0, y: 0, width: 1500, height: 1000),
                                          visible: CGRect(x: 0, y: 80, width: 1500, height: 890), notch: 32)
    private let second = MascotPlace.Screen(id: 2, name: "Desk", frame: CGRect(x: 1500, y: 100, width: 1920, height: 1080),
                                            visible: CGRect(x: 1500, y: 100, width: 1920, height: 1055))

    @Test func startsCentredUnderTheMenuBarOrTheNotch() {
        let frame = MascotPlace.frame(nil, on: [main, second])
        #expect(frame.midX == 750 && frame.maxY == 968)
    }

    @Test func readsWhatTheOldOverlayWroteAndWritesTheSame() throws {
        let file = FileManager.default.temporaryDirectory.appending(path: "nova-place-\(UUID().uuidString).json")
        defer { try? FileManager.default.removeItem(at: file) }
        try Data(#"{"x":1600,"y":-40,"screen_id":2,"screen_name":"Desk","rel_x":100,"rel_top":140}"#.utf8).write(to: file)
        let frame = MascotPlace.frame(.load(file), on: [main, second])
        #expect(frame.origin == CGPoint(x: 1600, y: 900))
        let place = MascotPlace(frame: frame, on: second, primaryHeight: 1000)
        place.save(file)
        #expect(MascotPlace.load(file) == place)
        #expect(MascotPlace.frame(place, on: [main, second]) == frame)
        #expect(MascotPlace.frame(place, on: [main]) == MascotPlace.top(of: main))     // its screen is unplugged
    }

    @Test func staysWhollyOnItsScreen() {
        let frame = MascotPlace.clamp(CGPoint(x: 4000, y: -400), to: main)
        #expect(main.visible.contains(frame))
        #expect(MascotPlace.screen(for: CGRect(x: 1400, y: 300, width: 220, height: 140), of: [main, second]) == second)
    }
}

@Suite struct SocketTests {
    @Test func answersAndHandsOver() async throws {
        let path = "/tmp/nova-\(UUID().uuidString.prefix(8)).sock"
        let replies = await Task.detached { () -> [JSONValue?] in
            let server = SocketServer(path: path) { ["ok": true, "echo": $0["cmd"] ?? .null] }
            guard server.start() else { return [] }
            let first = LocalSocket.send(["cmd": "ping"], to: path)
            server.stop()
            return [first, LocalSocket.send(["cmd": "ping"], to: path)]
        }.value
        #expect(replies == [["ok": true, "echo": "ping"], nil])
    }
}
