import Foundation
import QuartzCore
import Testing
@testable import NovaApp

@Suite struct AvatarTests {
    private let parts = AvatarParts.shared!

    private func look(_ picks: [String: String] = [:]) -> JSONValue {
        .object(["style": .string("avatar"),
                 "avatar": .object(["parts": .object(picks.mapValues(JSONValue.string)),
                                    "colours": .object(["skin": .string("#c98b60"), "hair": .string("#3a2218")])])])
    }

    private func page(_ state: String = "listening") -> MascotPage {
        let page = MascotPage()
        page.apply(["look": look()])
        page.apply(["state": .string(state)])
        return page
    }

    /// The same face, give or take the last digit of a float. An extra at zero is one that is not there.
    private func same(_ a: AvatarFace, _ b: AvatarFace) -> Bool {
        func numbers(_ f: AvatarFace) -> [Double] {
            var out: [Double] = f.browL + f.browR + f.lid + f.mouth + f.look
            out += [f.lidW, f.open, f.size, f.pupil, f.teeth, f.tongue, f.blush, f.tilt, f.dy]
            out += parts.extras.keys.sorted().map { f.extras[$0] ?? 0 }
            return out
        }
        return zip(numbers(a), numbers(b)).allSatisfy { abs($0 - $1) < 1e-6 }
    }

    /// Where the face is going, once it has got there.
    private func settled(_ page: MascotPage) -> AvatarFace { page.avatarFace(at: CACurrentMediaTime() + 30)! }

    @Test func everyPathOfTheFileIsOne() {
        let options = parts.slots.compactMap(\.options).flatMap(\.values)
        var shapes: [AvatarParts.Shape] = parts.base.values.flatMap { $0 }
        shapes += options.flatMap { $0.layers.values.flatMap { $0 } }
        shapes += parts.extras.values.flatMap { $0 }
        shapes += parts.eye.iris + parts.eye.under + [parts.cheeks.shape]
        #expect(shapes.count > 80)
        for shape in shapes { #expect(AvatarParts.path(shape.d) != nil, "\(shape.d)") }
        #expect(AvatarParts.path(parts.eye.white) != nil)
        #expect(AvatarParts.path("M1 2Q3 4 5 6") == nil)
    }

    @Test func everyVariantOnlyNamesLayersThatAreDrawn() {
        for slot in parts.slots {
            for (name, option) in slot.options ?? [:] {
                #expect(Set(option.layers.keys).union(option.hides).isSubset(of: parts.layers), "\(slot.id) \(name)")
                let art = AvatarArt(parts: parts, look: AvatarLook(look([slot.id: name])["avatar"]!)!)
                for layer in option.layers.keys where !art.shapes(layer).isEmpty {
                    #expect(art.picture(art.shapes(layer)) != nil, "\(slot.id) \(name) \(layer)")
                }
            }
        }
    }

    @Test func everyFaceHasTheSamePoints() {
        let neutral = AvatarFace(parts.faces["neutral"]!)
        for (name, drawn) in parts.faces {
            let face = AvatarFace(drawn)
            let counts: [Int] = [face.browL.count, face.browR.count, face.lid.count, face.mouth.count, face.look.count]
            let wanted: [Int] = [8, 8, 8, 14, 2]
            #expect(counts == wanted, "\(name)")
            #expect(face.extras.keys.allSatisfy { parts.extras[$0] != nil }, "\(name)")
        }
        #expect(parts.mouths.values.allSatisfy { $0.mouth.count == neutral.mouth.count })
        #expect(Feeling.allCases.allSatisfy { parts.faces[$0.rawValue] != nil })
        #expect(MascotState.allCases.allSatisfy { parts.states[$0.rawValue].flatMap { parts.faces[$0] } != nil })
    }

    @Test func theMascotStaysUntilAnAvatarIsChosen() {
        #expect(MascotLook().avatar == nil)
        #expect(MascotLook(.object(["style": .string("mascot")])).avatar == nil)
        let page = MascotPage()
        #expect(page.avatarArt == nil && page.avatarFace(at: 0) == nil)
        page.apply(["look": look()])
        #expect(page.avatarArt != nil && page.avatarMouth != nil && page.avatarLids.count == 2)
        page.apply(["look": .object([:])])
        #expect(page.avatarArt == nil && page.avatarMouth == nil && page.avatarLids.isEmpty)
    }

    @Test(arguments: Feeling.allCases)
    func aFeelingMovesTheFace(_ feeling: Feeling) {
        let page = page()
        let before = settled(page)
        page.apply(["feel": .string(feeling.rawValue)])
        #expect(!same(settled(page), before))
        #expect(same(settled(page), AvatarFace(parts.faces[feeling.rawValue]!)))
        page.apply(["feel": ""])
        #expect(same(settled(page), before))
    }

    @Test func theFaceMovesOverAndDoesNotJump() {
        let page = page()
        let start = CACurrentMediaTime()
        page.apply(["feel": "surprised"])
        let from = AvatarFace(parts.faces["neutral"]!), to = AvatarFace(parts.faces["surprised"]!)
        let between = page.avatarFace(at: start + 0.06)!
        #expect(between.size > from.size && between.size < to.size)
    }

    @Test func theVoiceOpensTheMouthAndTheLayerFollows() {
        let page = page("speaking")
        let closed = AvatarArt.mouth(settled(page).mouth)
        let start = CACurrentMediaTime()
        page.apply(["talk": .object(["in": .number(0), "every": .number(0.1),
                                     "levels": .array(Array(repeating: .number(0.9), count: 20))])])
        let open = AvatarArt.mouth(page.avatarFace(at: start + 1)!.mouth)
        #expect(open.boundingBox.height > closed.boundingBox.height + 5)
        #expect(page.avatarMouth!.animationKeys()?.isEmpty == false)
        #expect(abs(AvatarArt.mouth(page.avatarFace(at: start + 30)!.mouth).boundingBox.height - closed.boundingBox.height) < 1e-6)
    }

    @Test func sleepShutsTheEyes() {
        let page = page("sleeping")
        #expect(settled(page).open == 0 && page.blinkers.allSatisfy { $0.animation(forKey: "blink") == nil })
        page.apply(["state": "listening"])
        #expect(settled(page).open == 1 && page.blinkers.allSatisfy { $0.animation(forKey: "blink") != nil })
    }

    @Test func whatStandsStillHasNoAnimation() {
        let page = page()
        // Nothing runs frame by frame: at rest only repeating animations and the blink remain.
        func layers(_ layer: CALayer) -> [CALayer] { [layer] + (layer.sublayers ?? []).flatMap(layers) }
        let moving = layers(page.root).filter { $0.animationKeys()?.isEmpty == false }
        #expect(moving.count < layers(page.root).count / 2)
    }
}
