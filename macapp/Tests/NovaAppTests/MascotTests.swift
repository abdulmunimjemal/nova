import Foundation
import QuartzCore
import Testing
@testable import NovaApp

@Suite struct MascotTests {
    private let talk: [String: JSONValue] = [
        "talk": .object(["in": .number(0), "every": .number(0.1), "levels": .array(Array(repeating: .number(0.8), count: 5))]),
    ]

    @Test func readsTalkFromThePipe() {
        let line = Data(#"{"talk":{"in":0.25,"every":0.05,"levels":[0,0.5,1]}}"#.utf8)
        #expect(EnginePipe.parse(line) == [.talk(start: 0.25, every: 0.05, levels: [0, 0.5, 1])])
        #expect(EnginePipe.parse(Data(#"{"talk":{"in":0,"every":0,"levels":[1]}}"#.utf8)).isEmpty)
        #expect(EnginePipe.parse(Data(#"{"talk":{"levels":[1]}}"#.utf8)).isEmpty)
    }

    /// The expected numbers come from running mouthPath of novakit/ui/overlay/nova.html.
    @Test func theMouthIsTheOneThePageDraws() {
        // mouthPath(70, 87.5, 6.6, 0.9, 0.5, 0): M63.4 87.5 Q70 92.684 76.6 87.5 Q70 108.884 63.4 87.5 Z
        let open = Mouth(cx: 70, cy: 87.5, half: 6.6, smile: 0.9, open: 0.5, purse: 0)
        #expect(close(open.left, 63.4, 87.5) && close(open.right, 76.6, 87.5))
        #expect(close(quad(open.left, open.upper1), 70, 92.684))
        #expect(close(quad(open.right, open.lower1), 70, 108.884))
        // mouthPath(73, 87.5, 3.2, 0.1, 0, 1): M70.6 88 C70.6 84.88 75.4 84.88 75.4 88 C75.4 91.12 70.6 91.12 70.6 88 Z
        let pursed = Mouth(cx: 73, cy: 87.5, half: 3.2, smile: 0.1, open: 0, purse: 1)
        #expect(close(pursed.left, 70.6, 88) && close(pursed.right, 75.4, 88))
        #expect(close(pursed.upper1, 70.6, 84.88) && close(pursed.upper2, 75.4, 84.88))
        #expect(close(pursed.lower1, 75.4, 91.12) && close(pursed.lower2, 70.6, 91.12))
    }

    @Test func theMouthFollowsTheVoiceWhileSpeaking() {
        let page = MascotPage()
        page.apply(["state": "speaking"])
        let start = CACurrentMediaTime()
        page.apply(talk)
        #expect(page.talkLevel(at: start + 0.3) > 0.75)
        #expect(page.mouthOpen(at: start + 0.3) > 0.7)
        #expect(page.mouthOpen(at: start + 2) == 0)
    }

    @Test func aTalkWhileAsleepDoesNothing() {
        let page = MascotPage()
        let start = CACurrentMediaTime()
        page.apply(talk)
        #expect(page.talkLevel(at: start + 0.3) == 0)
        page.apply(["state": "speaking"])
        #expect(page.talkLevel(at: start + 0.3) == 0)
    }

    @Test func aShortLineWhileThinkingMovesTheMouthToo() {
        let page = MascotPage()
        page.apply(["state": "thinking"])
        let start = CACurrentMediaTime()
        page.apply(talk)
        #expect(page.mouthOpen(at: start + 0.3) > 0.7)
        #expect(page.mouthOpen(at: start + 2) == 0)
    }

    @Test func leavingSpeakingClosesTheMouthAndDropsTheTalk() {
        let page = MascotPage()
        page.apply(["state": "speaking"])
        let start = CACurrentMediaTime()
        page.apply(talk)
        page.apply(["state": "listening"])
        #expect(page.talkLevel(at: start + 0.3) == 0 && page.mouthOpen(at: start + 0.3) == 0)
        page.apply(["state": "speaking"])
        #expect(page.talkLevel(at: start + 0.3) == 0)
    }

    /// The engine sends waking, the greeting's sound, then listening: the mouth still says it.
    @Test func theMouthSaysTheWakeGreeting() {
        let page = MascotPage()
        page.apply(["state": "waking"])
        let start = CACurrentMediaTime()
        page.apply(talk)
        page.apply(["state": "listening"])
        #expect(page.talkLevel(at: start + 0.3) > 0.75)
        page.apply(["state": "sleeping"])
        #expect(page.talkLevel(at: start + 0.3) == 0)
    }

    @Test func readsAFeelingFromThePipe() {
        #expect(EnginePipe.parse(Data(#"{"feel":"happy"}"#.utf8)) == [.feel("happy")])
        #expect(EnginePipe.parse(Data(#"{"feel":""}"#.utf8)) == [.feel("")])
        #expect(EnginePipe.parse(Data(#"{"feel":3}"#.utf8)).isEmpty)
    }

    @Test func anUnknownFeelingIsIgnoredAndAnEmptyOneClears() {
        let page = MascotPage()
        page.apply(["state": "listening"])
        page.apply(["feel": "sad"])
        page.apply(["feel": "bored"])
        #expect(page.shownFeeling == .sad)
        page.apply(["feel": ""])
        #expect(page.shownFeeling == nil)
    }

    @Test func noFeelingWhileAsleepAndSleepClearsIt() {
        let page = MascotPage()
        page.apply(["feel": "happy"])
        #expect(page.shownFeeling == nil)
        page.apply(["state": "listening"])
        #expect(page.shownFeeling == nil)
        page.apply(["feel": "happy"])
        page.apply(["state": "sleeping"])
        #expect(page.shownFeeling == nil)
        page.apply(["state": "listening"])
        #expect(page.shownFeeling == nil)
    }

    @Test func aFeelingStaysFromOneStateToTheNext() {
        let page = MascotPage()
        page.apply(["state": "listening", "feel": "proud"])
        page.apply(["state": "speaking"])
        #expect(page.shownFeeling == .proud)
    }

    @Test func aProblemWinsOverAFeeling() {
        let page = MascotPage()
        page.apply(["state": "speaking"])
        page.apply(["feel": "laughing"])
        page.apply(["state": "error"])
        #expect(page.shownFeeling == nil)
        page.apply(["feel": "happy"])
        #expect(page.shownFeeling == nil)
        page.apply(["state": "listening"])
        #expect(page.shownFeeling == .happy)
    }

    @Test(arguments: Feeling.allCases)
    func theVoiceStillOpensTheMouthUnderAFeeling(_ feeling: Feeling) async throws {
        let page = MascotPage()
        page.apply(["state": "speaking"])
        page.apply(["feel": .string(feeling.rawValue)])
        try await Task.sleep(for: .seconds(1))           // the face has sprung into place
        let start = CACurrentMediaTime()
        page.apply(["talk": .object(["in": .number(0), "every": .number(0.1),
                                     "levels": .array(Array(repeating: .number(0.8), count: 5))])])
        #expect(page.mouthOpen(at: start + 0.3) > page.mouthOpen(at: start + 2) + 0.2)
    }

    @Test func theLoudnessOfTheMicNeverOpensTheMouth() {
        let page = MascotPage()
        page.apply(["state": "speaking", "level": .number(1)])
        #expect(page.mouthOpen(at: CACurrentMediaTime() + 0.5) == 0)
    }

    @Test func aSecondPieceFollowsTheFirst() {
        var track = TalkTrack()
        track.add(start: 10, every: 0.1, levels: [1, 1, 1], now: 10)
        track.add(start: 10.3, every: 0.1, levels: [1, 1, 1], now: 10)
        #expect(track.value(10.29) > 0.95 && track.value(10.31) > 0.95 && track.value(10.55) > 0.95)
        // It closes gently, then fully.
        #expect(track.value(10.65) > 0.2 && track.value(10.65) < 0.8)
        #expect(track.value(12) == 0)
    }

    @Test func aSpringArrivesAndKeepsItsSpeedWhenTurned() {
        var spring = Spring(0, 90, 17)
        spring.aim(1, at: 0)
        let midway = spring.at(0.1)
        spring.aim(0, at: 0.1)
        #expect(abs(spring.at(0.1).value - midway.value) < 1e-9 && abs(spring.at(0.1).velocity - midway.velocity) < 1e-9)
        #expect(abs(spring.value(spring.rest)) < 0.003)
    }

    @Test func theCharacterGrowsAndRisesAsItWakes() async throws {
        let page = MascotPage()
        let asleep = page.character
        page.apply(["state": "listening"])
        try await Task.sleep(for: .seconds(1.5))
        #expect(asleep.width == 44)
        #expect(page.character.width == 80 && page.character.midX == 110)
        #expect(abs(page.character.minY - 12) <= 1)
    }

    /// Some shades, as the engine sends them for a colour (the maths is tested in tests/test_mascot_look.py).
    private static let teal: JSONValue = ["#8f7df5": "#3fc4b9", "#9d8cfb": "#48d3c7"]

    private func look(_ shades: JSONValue = [:], tip: String = "star", cheeks: Bool = true) -> [String: JSONValue] {
        ["look": .object(["shades": shades, "tip": .string(tip), "cheeks": .bool(cheeks)])]
    }

    @Test func readsALookFromThePipe() {
        let line = Data(##"{"look":{"colour":"#48d3c7","tip":"none","cheeks":false,"shades":{"#9d8cfb":"#48d3c7"}}}"##.utf8)
        guard case .look(let value)? = EnginePipe.parse(line).first else {
            Issue.record("no look")
            return
        }
        #expect(MascotLook(value) == MascotLook(shades: [0x9d8cfb: RGB(0x48d3c7)], tip: .bare, cheeks: false))
        #expect(MascotLook(.object(["shades": ["nonsense": "#48d3c7"], "tip": "crown"])) == MascotLook())
    }

    @Test func theDefaultLookChangesNoColour() {
        let page = MascotPage()
        page.apply(look())
        #expect(page.look == MascotLook())
        for hex in [0xfbf8ff, 0x9d8cfb, 0x6a57e6, 0x1b1540, 0xc9bbff, 0xffffff] {
            #expect(MascotLook().shade(hex) == RGB(hex))
        }
    }

    @Test func theLayersTakeTheColourTheTipAndTheCheeks() {
        let page = MascotPage()
        func shapes(_ layer: CALayer) -> [CAShapeLayer] {
            (layer as? CAShapeLayer).map { [$0] } ?? [] + (layer.sublayers ?? []).flatMap(shapes)
        }
        func filled(_ rgb: RGB) -> [CAShapeLayer] { shapes(page.root).filter { $0.fillColor == rgb.cg() } }
        let arm = RGB(0x8f7df5), cheek = RGB(0xff8cb6)
        #expect(filled(arm).count == 2 && filled(cheek).allSatisfy { !$0.isHidden })
        #expect(shapes(page.root).contains { $0.path == MascotArt.star })
        page.apply(look(Self.teal, tip: "heart", cheeks: false))
        #expect(filled(arm).isEmpty && filled(RGB(0x3fc4b9)).count == 2)
        #expect(filled(cheek).count == 2 && filled(cheek).allSatisfy(\.isHidden))     // pink still, and not shown
        #expect(shapes(page.root).contains { $0.path == MascotArt.tipHeart })
        #expect(!shapes(page.root).contains { $0.path == MascotArt.star })
        page.apply(look())
        #expect(filled(arm).count == 2 && filled(cheek).allSatisfy { !$0.isHidden })
    }

    @Test func aProblemLooksTheSameInEveryColour() {
        let page = MascotPage(), plain = MascotPage()
        page.apply(look(Self.teal))
        for one in [page, plain] { one.apply(["state": "listening", "alarm": "No answer."]) }
        func fills(_ layer: CALayer) -> [CGColor] {
            ((layer as? CAShapeLayer)?.fillColor.map { [$0] } ?? []) + (layer.sublayers ?? []).flatMap(fills)
        }
        #expect(fills(page.root) == fills(plain.root))
    }

    /// Development: NOVA_MASCOT_SHOTS=/some/folder writes the pictures there.
    @Test(.enabled(if: ProcessInfo.processInfo.environment["NOVA_MASCOT_SHOTS"] != nil))
    func drawsThePictures() throws {
        let folder = ProcessInfo.processInfo.environment["NOVA_MASCOT_SHOTS"]!
        try MascotShots.write(to: URL(filePath: folder))
    }

    private func quad(_ from: CGPoint, _ control: CGPoint) -> CGPoint {
        CGPoint(x: from.x + (control.x - from.x) * 1.5, y: from.y + (control.y - from.y) * 1.5)
    }

    private func close(_ p: CGPoint, _ x: Double, _ y: Double) -> Bool { abs(p.x - x) < 1e-9 && abs(p.y - y) < 1e-9 }
}
