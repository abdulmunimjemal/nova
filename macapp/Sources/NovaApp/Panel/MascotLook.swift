import Foundation
import Observation

/// How the user wants Nova to look: the mascot.* settings, which the engine sends as
/// {"look": {"colour": "#rrggbb", "tip": "star", "cheeks": true, "style": "mascot"}}, with "avatar" when that is the style.
nonisolated struct MascotLook: Equatable, Sendable {
    enum Tip: String, CaseIterable, Sendable {
        case star, heart, dot
        case bare = "none"
    }

    /// The colour the mascot is drawn in: the main one of its body.
    static let violet = RGB(0x9d8cfb)

    var colour = violet
    var tip = Tip.star
    var cheeks = true
    /// The avatar in the mascot's place; nil for the mascot.
    var avatar: AvatarLook?

    init(colour: RGB = violet, tip: Tip = .star, cheeks: Bool = true) {
        (self.colour, self.tip, self.cheeks) = (colour, tip, cheeks)
    }

    /// What is missing or unreadable is as the mascot is drawn.
    init(_ value: JSONValue) {
        if let text = value["colour"]?.string, text.count == 7, text.hasPrefix("#"), let hex = Int(text.dropFirst(), radix: 16) {
            colour = RGB(hex)
        }
        tip = value["tip"]?.string.flatMap(Tip.init) ?? .star
        cheeks = value["cheeks"]?.bool ?? true
        if value["style"]?.string == "avatar" { avatar = value["avatar"].flatMap(AvatarLook.init) }
    }

    /// One of the mascot's violet colours in the chosen colour. The hue turns from violet's to the chosen one's,
    /// saturation follows, and lightness moves so violet lands on the chosen colour while black stays black and white
    /// stays white. The setup page does the same (novakit/ui/web/setup.js).
    func recolour(_ rgb: RGB) -> RGB {
        guard colour != Self.violet else { return rgb }
        let own = rgb.hsl, from = Self.violet.hsl, to = colour.hsl
        let aim = min(max(to.l, 0.55), 0.8)                    // the dark face stays readable on any body
        return RGB(hue: (own.h + to.h - from.h + 360).truncatingRemainder(dividingBy: 360),
                   saturation: min(1, own.s * to.s / from.s),
                   lightness: own.l <= from.l ? own.l * aim / from.l : aim + (own.l - from.l) * (1 - aim) / (1 - from.l))
    }
}

/// The look for the window's own small mascots.
@Observable
final class MascotLooks {
    static let shared = MascotLooks()
    var look = MascotLook()
}
