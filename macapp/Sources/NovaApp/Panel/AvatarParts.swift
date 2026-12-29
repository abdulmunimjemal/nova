import Foundation
import QuartzCore

/// The avatar's art, read from novakit/ui/avatar/parts.json: the file the web page draws from too. Nothing about the
/// drawing is written here. One 200 by 200 space, paths of absolute M, L, C and Z.
nonisolated struct AvatarParts: Decodable, Sendable {
    struct Shape: Decodable, Sendable {
        var d: String
        var fill, stroke: String?
        var w, op: Double?
        var evenodd: Bool?
    }

    /// One thing to pick: shapes for some of the layers, and what it changes besides.
    struct Option: Decodable, Sendable {
        var layers: [String: [Shape]] = [:]
        var hides: [String] = []
        var mouthDy, browLift, w: Double?
        var bend: [Double]?

        private struct Key: CodingKey {
            var stringValue: String
            var intValue: Int? { nil }
            init(stringValue: String) { self.stringValue = stringValue }
            init?(intValue: Int) { nil }
        }

        init(from decoder: Decoder) throws {
            let box = try decoder.container(keyedBy: Key.self)
            for key in box.allKeys {
                switch key.stringValue {
                case "name", "surprise_without": continue
                case "hides": hides = try box.decode([String].self, forKey: key)
                case "mouthDy": mouthDy = try box.decode(Double.self, forKey: key)
                case "browLift": browLift = try box.decode(Double.self, forKey: key)
                case "w": w = try box.decode(Double.self, forKey: key)
                case "bend": bend = try box.decode([Double].self, forKey: key)
                default: layers[key.stringValue] = try box.decode([Shape].self, forKey: key)
                }
            }
        }
    }

    struct Slot: Decodable, Sendable {
        var id: String
        var `default`: String
        var options: [String: Option]?
    }

    struct Gradient: Decodable, Sendable {
        struct Stop: Decodable, Sendable {
            var at: Double, colour: String, alpha = 1.0
            init(from decoder: Decoder) throws {
                var list = try decoder.unkeyedContainer()
                at = try list.decode(Double.self)
                colour = try list.decode(String.self)
                if !list.isAtEnd { alpha = try list.decode(Double.self) }
            }
        }
        var type: String
        var at, from, to: [Double]?
        var r: Double?
        var stops: [Stop]
    }

    struct Eye: Decodable, Sendable { var at: [[Double]]; var white: String; var iris, under: [Shape] }
    struct Cheeks: Decodable, Sendable { var at: [[Double]]; var shape: Shape }
    struct Mouth: Decodable, Sendable { var fill, stroke, teeth, tongue: String; var w: Double; var tongueSize: [Double] }
    struct Halo: Decodable, Sendable { var colour: String }
    struct Line: Decodable, Sendable { var stroke: String }
    struct Shape2: Decodable, Sendable { var mouth: [Double]; var teeth, tongue: Double }

    /// A face as parts.json writes it.
    struct Drawn: Decodable, Sendable {
        var browL, browR, lid, mouth, look: [Double]
        var lidW, open, size, pupil, teeth, tongue, blush, tilt, dy: Double
        var extras: [String]
    }

    var view, fade, neck: [Double]
    var layers, still: [String]
    var base: [String: [Shape]]
    var halo: Halo
    var gradients: [String: Gradient]
    var slots: [Slot]
    var eye: Eye
    var cheeks: Cheeks
    var mouth: Mouth
    var brow, lid: Line
    var faces: [String: Drawn]
    var states: [String: String]
    var mouths: [String: Shape2]
    var talk: [[TalkKey]]
    var extras: [String: [Shape]]

    enum TalkKey: Decodable, Sendable {
        case level(Double), name(String)
        init(from decoder: Decoder) throws {
            let box = try decoder.singleValueContainer()
            if let n = try? box.decode(Double.self) { self = .level(n) } else { self = .name(try box.decode(String.self)) }
        }
    }

    /// The option picked for a slot, else its default. Nil for a colour slot.
    func option(_ slot: String, _ picks: [String: String]) -> Option? {
        guard let slot = slots.first(where: { $0.id == slot }), let options = slot.options else { return nil }
        return picks[slot.id].flatMap { options[$0] } ?? options[slot.default]
    }

    // MARK: The file

    /// Inside Nova.app, else beside the source (swift test and the development pictures).
    static var file: URL {
        Bundle.main.url(forResource: "parts", withExtension: "json")
            ?? URL(fileURLWithPath: #filePath).appending(path: "../../../../../novakit/ui/avatar/parts.json").standardizedFileURL
    }

    static let shared: AvatarParts? = {
        do { return try JSONDecoder().decode(AvatarParts.self, from: Data(contentsOf: file)) } catch {
            NSLog("Nova: the avatar's parts could not be read: \(error)")
            return nil
        }
    }()

    /// A path of absolute M, L, C and Z. Nil for anything else.
    static func path(_ d: String) -> CGPath? {
        let path = CGMutablePath()
        var numbers: [Double] = [], command: Character = " ", token = ""
        func take() -> Bool {
            guard !token.isEmpty else { return true }
            guard let n = Double(token) else { return false }
            numbers.append(n)
            token = ""
            let point = { (i: Int) in CGPoint(x: numbers[i], y: numbers[i + 1]) }
            switch (command, numbers.count) {
            case ("M", 2): path.move(to: point(0))
            case ("L", 2): path.addLine(to: point(0))
            case ("C", 6): path.addCurve(to: point(4), control1: point(0), control2: point(2))
            default: return true
            }
            numbers = []
            return true
        }
        for c in d {
            if c == " " { if !take() { return nil } }
            else if "MLCZ".contains(c) {
                if !take() || !numbers.isEmpty { return nil }
                command = c
                if c == "Z" { path.closeSubpath() }
            } else { token.append(c) }
        }
        return take() && numbers.isEmpty && !path.isEmpty ? path : nil
    }
}

/// The face at one moment: every number that changes with a feeling or with the voice.
nonisolated struct AvatarFace: Equatable, Sendable {
    var browL, browR, lid, mouth, look: [Double]
    var lidW, open, size, pupil, teeth, tongue, blush, tilt, dy: Double
    var extras: [String: Double]

    init(_ drawn: AvatarParts.Drawn) {
        (browL, browR, lid, mouth, look) = (drawn.browL, drawn.browR, drawn.lid, drawn.mouth, drawn.look)
        (lidW, open, size, pupil) = (drawn.lidW, drawn.open, drawn.size, drawn.pupil)
        (teeth, tongue) = (drawn.teeth, drawn.tongue)
        (blush, tilt, dy) = (drawn.blush, drawn.tilt, drawn.dy)
        extras = Dictionary(drawn.extras.map { ($0, 1.0) }, uniquingKeysWith: max)
    }

    /// Between two faces. Every path has the same points in both, so it moves from one to the other.
    static func mix(_ a: AvatarFace, _ b: AvatarFace, _ t: Double) -> AvatarFace {
        func number(_ x: Double, _ y: Double) -> Double { x + (y - x) * t }
        func list(_ x: [Double], _ y: [Double]) -> [Double] { zip(x, y).map(number) }
        var out = a
        (out.browL, out.browR, out.lid) = (list(a.browL, b.browL), list(a.browR, b.browR), list(a.lid, b.lid))
        (out.mouth, out.look) = (list(a.mouth, b.mouth), list(a.look, b.look))
        (out.lidW, out.open, out.size) = (number(a.lidW, b.lidW), max(0, number(a.open, b.open)), number(a.size, b.size))
        out.pupil = number(a.pupil, b.pupil)
        (out.teeth, out.tongue, out.blush) = (number(a.teeth, b.teeth), number(a.tongue, b.tongue), number(a.blush, b.blush))
        (out.tilt, out.dy) = (number(a.tilt, b.tilt), number(a.dy, b.dy))
        out.extras = Dictionary(uniqueKeysWithValues: Set(a.extras.keys).union(b.extras.keys).map {
            ($0, min(1, max(0, number(a.extras[$0] ?? 0, b.extras[$0] ?? 0))))
        })
        return out
    }

    /// The mouth as the voice opens it: from the face's own through the shapes of parts.talk.
    func talking(_ voice: Double, _ parts: AvatarParts) -> AvatarFace {
        guard voice > 0.001 else { return self }
        var from = (level: 0.0, mouth: mouth, teeth: teeth, tongue: tongue)
        for key in parts.talk {
            guard key.count == 2, case .level(let level) = key[0], case .name(let name) = key[1],
                  let shape = parts.mouths[name] else { continue }
            let to = (level: level, mouth: shape.mouth, teeth: shape.teeth, tongue: shape.tongue)
            if voice < level {
                let t = (voice - from.level) / (level - from.level)
                var out = self
                out.mouth = zip(from.mouth, to.mouth).map { $0 + ($1 - $0) * t }
                (out.teeth, out.tongue) = (from.teeth + (to.teeth - from.teeth) * t, from.tongue + (to.tongue - from.tongue) * t)
                return out
            }
            from = to
        }
        var out = self
        (out.mouth, out.teeth, out.tongue) = (from.mouth, from.teeth, from.tongue)
        return out
    }
}

/// The avatar the user made, as the engine sends it inside the look: {"parts": {slot: pick}, "colours": {role: hex}}.
nonisolated struct AvatarLook: Equatable, Sendable {
    var parts: [String: String]
    var colours: [String: String]

    init?(_ value: JSONValue) {
        guard case .object(let parts)? = value["parts"], case .object(let colours)? = value["colours"] else { return nil }
        self.parts = parts.compactMapValues(\.string)
        self.colours = colours.compactMapValues(\.string)
    }
}
