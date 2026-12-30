import Foundation
import Observation

/// How the user wants Nova to look: the mascot.* settings, which the engine sends as
/// {"look": {"tip": "star", "cheeks": true, "style": "mascot", "shades": {...}}}, with "avatar" when that is the style.
nonisolated struct MascotLook: Equatable, Sendable {
    enum Tip: String, CaseIterable, Sendable {
        case star, heart, dot
        case bare = "none"
    }

    /// The chosen colour's shade of each violet the mascot is drawn in (novakit/settings/drawing.py works them out).
    var shades: [Int: RGB] = [:]
    var tip = Tip.star
    var cheeks = true
    /// The avatar in the mascot's place; nil for the mascot.
    var avatar: AvatarLook?

    func shade(_ violet: Int) -> RGB { shades[violet] ?? RGB(violet) }
}

nonisolated extension MascotLook {
    /// What is missing or unreadable is as the mascot is drawn.
    init(_ value: JSONValue) {
        if case .object(let sent)? = value["shades"] {
            for (violet, shade) in sent {
                if let from = RGB.hex(violet), let to = shade.string.flatMap(RGB.hex) { shades[from] = RGB(to) }
            }
        }
        tip = value["tip"]?.string.flatMap(Tip.init) ?? .star
        cheeks = value["cheeks"]?.bool ?? true
        if value["style"]?.string == "avatar" { avatar = value["avatar"].flatMap(AvatarLook.init) }
    }
}

/// The look for the window's own small mascots.
@Observable
final class MascotLooks {
    static let shared = MascotLooks()
    var look = MascotLook()
}
