import Foundation

/// The numbers behind the mascot's movement, taken from novakit/ui/overlay/nova.html. Everything here is a plain
/// function of time, so the page can work out a whole movement at once and hand it to Core Animation.
nonisolated enum MascotState: String, CaseIterable {
    case sleeping, waking, listening, thinking, speaking, acting, error
}

/// A face shown on top of what Nova is doing.
nonisolated enum Feeling: String, CaseIterable {
    case happy, laughing, sad, surprised, curious, sorry, proud, loving
}

/// Every animated parameter eases toward its target on a damped spring of mass one.
nonisolated struct Spring {
    var target: Double
    private(set) var k: Double, c: Double
    let k0: Double, c0: Double
    private var from: Double, velocity = 0.0, start = 0.0

    init(_ value: Double, _ k: Double, _ c: Double) {
        (from, target, self.k, self.c, k0, c0) = (value, value, k, c, k, c)
    }

    /// Value and speed at `t`, worked out directly, with no steps in between.
    func at(_ t: Double) -> (value: Double, velocity: Double) {
        let u0 = from - target
        if u0 == 0, velocity == 0 { return (target, 0) }
        let dt = max(0, t - start), g = c / 2
        let w = max(k - g * g, 1e-6).squareRoot(), decay = exp(-g * dt)
        let b = (velocity + g * u0) / w
        let cosine = cos(w * dt), sine = sin(w * dt)
        let u = decay * (u0 * cosine + b * sine)
        return (target + u, -g * u + decay * w * (b * cosine - u0 * sine))
    }

    func value(_ t: Double) -> Double { at(t).value }

    /// Head for a new target from wherever it is now, keeping its speed.
    mutating func aim(_ target: Double, at t: Double, bouncy: Bool = false, kick: Double? = nil) {
        let now = self.at(t)
        (from, velocity, start, self.target) = (now.value, kick ?? now.velocity, t, target)
        (k, c) = bouncy ? (230, 11) : (k0, c0)
    }

    /// When it can no longer be told apart from its target.
    var rest: Double {
        let size = abs(from - target) + abs(velocity) / max(k, 1).squareRoot()
        if size < 0.002 { return start }
        return start + min(2.5, log(size / 0.002) / (c / 2))
    }
}

nonisolated enum Param: CaseIterable {
    case cy, sc, squash, op, eye, lx, ly, brow, browOp, smile, mw, err, act, droop, glow, waves, dots, zzz, purse
    case tongueOut, sweat, wobble, bob, hover, drag, mode
    /// Only feelings move these; at zero the face is the plain one.
    case arc, lid, gape, hush, browLift, browRight, arch, blush, smirk, mouthSide, chin, tilt, bounce
    /// The avatar's way from one face to the next: 0 to 1.
    case face

    static let feelingOnly: [Param] = [.squash, .arc, .lid, .gape, .hush, .browLift, .browRight, .arch, .blush, .smirk,
                                       .mouthSide, .chin, .tilt, .bounce]

    var spring: Spring {
        switch self {
        case .cy: Spring(26, 90, 17)
        case .sc: Spring(0.55, 90, 17)
        case .squash: Spring(0, 160, 14)
        case .op: Spring(0.5, 60, 15)
        case .eye: Spring(0, 140, 18)
        case .lx: Spring(0, 70, 14)
        case .ly: Spring(0.2, 70, 14)
        case .brow, .browOp, .mw: Spring(self == .mw ? 5 : 0, 120, 18)
        case .smile: Spring(0.6, 120, 18)
        case .err, .act: Spring(0, 90, 16)
        case .droop: Spring(1, 60, 12)
        case .glow: Spring(0.2, 80, 16)
        case .waves, .dots: Spring(0, 100, 18)
        case .zzz: Spring(1, 60, 16)
        case .purse: Spring(0, 120, 18)
        case .tongueOut, .sweat: Spring(0, 120, 16)
        case .wobble, .bob: Spring(0, 60, 14)
        case .hover: Spring(0, 200, 20)
        case .drag: Spring(0, 200, 18)
        case .mode: Spring(0, 90, 18)
        case .face: Spring(1, 170, 22)
        case .arc, .lid, .gape, .hush, .browLift, .browRight, .arch, .blush, .smirk, .mouthSide, .chin, .tilt, .bounce:
            Spring(0, 120, 17)
        }
    }
}

nonisolated extension MascotState {
    var targets: [Param: Double] {
        let keys: [Param] = [.cy, .sc, .op, .eye, .lx, .ly, .brow, .browOp, .smile, .mw, .err, .act, .droop, .glow,
                             .waves, .dots, .zzz, .purse, .tongueOut, .sweat, .wobble, .bob]
        let row: [Double] = switch self {
        case .sleeping:  [25, 0.55, 0.5, 0, 0, 0.2, 0, 0, 0.55, 4.6, 0, 0, 1, 0.18, 0, 0, 1, 0, 0, 0, 0, 0]
        case .waking:    [66, 1, 1, 1.05, 0, -0.1, 0, 0, 1.0, 6.5, 0, 0, 0, 1.0, 0, 0, 0, 0, 0, 0, 0, 0]
        case .listening: [66, 1, 1, 1, 0, 0, 0.15, 0, 0.75, 5.5, 0, 0, 0, 0.55, 1, 0, 0, 0, 0, 0, 0, 0.4]
        case .thinking:  [66, 1, 1, 0.92, 0.75, -0.85, 0.35, 0.75, 0.1, 3.2, 0, 0, -0.35, 0.5, 0, 1, 0, 1, 0, 0, 1, 0.3]
        case .speaking:  [66, 1, 1, 1, 0, 0.05, 0, 0, 0.9, 6.6, 0, 0, 0, 0.6, 0, 0, 0, 0, 0, 0, 0, 1]
        case .acting:    [66, 1, 1, 0.62, 0.65, 0.55, -0.55, 0.7, 0.35, 4.6, 0, 1, 0.25, 0.6, 0, 0, 0, 0, 1, 0, 0, 0.2]
        case .error:     [66, 1, 1, 1.12, 0, 0.1, 1, 1, -0.85, 6, 1, 0, 0.6, 0.45, 0, 0, 0, 0, 0, 1, 0, 0]
        }
        return Dictionary(uniqueKeysWithValues: zip(keys, row))
    }
}

nonisolated extension Feeling {
    /// What it puts in place of the state's own targets. Everything it leaves out stays as the state has it.
    var targets: [Param: Double] {
        // Every feeling owns the face, so nothing of the state's face shows through.
        var face: [Param: Double] = [.eye: 1, .lx: 0, .ly: 0, .brow: 0, .browOp: 0, .smile: 0.9, .mw: 6,
                                     .purse: 0, .tongueOut: 0, .sweat: 0]
        let own: [Param: Double] = switch self {
        case .happy:     [.smile: 1.8, .mw: 8.8, .gape: 0.18, .browOp: 0.9, .browLift: 2.5, .arch: 1.2, .blush: 0.6,
                          .hush: 0.4, .bob: 1.6]
        case .laughing:  [.arc: 1, .smile: 0.8, .mw: 9.5, .gape: 0.5, .hush: 0.6, .browOp: 0.9, .browLift: 3,
                          .arch: 1.5, .blush: 0.3, .chin: 2, .bounce: 1]
        case .sad:       [.eye: 0.8, .ly: 0.9, .brow: 1.5, .browOp: 1, .smile: -1.15, .mw: 5.5, .hush: 0.65,
                          .droop: 1.1, .glow: 0.15, .wobble: 0.55, .bob: 0]
        case .surprised: [.eye: 1.25, .browOp: 1, .browLift: 5, .arch: 2.6, .purse: 1, .gape: 0.3, .hush: 0.5,
                          .mouthSide: -3, .smile: 0, .droop: -0.25]
        case .curious:   [.lx: 0.85, .ly: -0.6, .browOp: 1, .browRight: 5.5, .brow: -0.1, .smile: 0.7, .mw: 3.8,
                          .hush: 0.4, .mouthSide: 2, .smirk: 6, .tilt: 9]
        case .sorry:     [.eye: 0.85, .lx: -0.75, .ly: 1, .brow: 1, .browOp: 1, .smile: 0.75, .mw: 3.8, .hush: 0.6,
                          .smirk: -7, .blush: 1, .sweat: 1, .tilt: -6, .droop: 0.45, .bob: 0]
        case .proud:     [.eye: 0.66, .lid: 1, .ly: -0.7, .browOp: 1, .browLift: 3, .arch: 1.8, .smile: 1.5, .mw: 7.5,
                          .smirk: 7, .mouthSide: 1.2, .hush: 0.5, .chin: 4, .squash: -0.06, .droop: -0.2, .glow: 0.9]
        case .loving:    [.arc: 1, .smile: 1.15, .mw: 5.5, .hush: 0.55, .blush: 1, .tilt: 7, .glow: 0.8]
        }
        face.merge(own) { _, new in new }
        return face
    }
}

/// The mic loudness, smoothed: quick to rise, slower to fall.
nonisolated struct LevelEase {
    private(set) var target = 0.0
    private var from = 0.0, start = 0.0, tau = 0.02

    func value(_ t: Double) -> Double { target + (from - target) * exp(-max(0, t - start) / tau) }

    mutating func aim(_ level: Double, at t: Double) {
        let now = value(t)
        (from, start, target) = (now, t, min(max(level, 0), 1))
        tau = target > now ? 0.021 : 0.084
    }

    var rest: Double { start + (abs(from - target) < 0.005 ? 0 : tau * log(abs(from - target) / 0.005)) }
}

/// The loudness of Nova's voice as it will sound, piece after piece, smoothed like the level above.
nonisolated struct TalkTrack {
    static let step = 1.0 / 60
    private struct Piece { var start, every: Double; var levels: [Double]
        var end: Double { start + every * Double(levels.count) }
    }
    private var pieces: [Piece] = []
    private var origin = 0.0
    private(set) var samples: [Double] = []

    var end: Double { samples.isEmpty ? 0 : origin + Double(samples.count - 1) * Self.step }
    var isEmpty: Bool { samples.isEmpty }

    func value(_ t: Double) -> Double {
        let at = (t - origin) / Self.step
        guard at >= 0, at < Double(samples.count - 1) else { return 0 }
        let i = Int(at), part = at - Double(i)
        return samples[i] + (samples[i + 1] - samples[i]) * part
    }

    mutating func add(start: Double, every: Double, levels: [Double], now: Double) {
        guard every > 0, every.isFinite, start.isFinite, !levels.isEmpty, start - now < 60 else { return }
        var level = value(now)
        pieces.removeAll { $0.end <= now }
        pieces.append(Piece(start: start, every: min(every, 1), levels: levels.prefix(4000).map {
            $0.isFinite ? min(max($0, 0), 1) : 0
        }))
        let last = pieces.map(\.end).max() ?? now
        origin = now
        samples = [level]
        var t = now
        while t < last || level > 0.005 {
            t += Self.step
            // The newest piece wins where two overlap.
            let raw = pieces.last { t >= $0.start && t < $0.end }.map {
                $0.levels[min($0.levels.count - 1, Int((t - $0.start) / $0.every))]
            } ?? 0
            level += (raw - level) * (raw > level ? 0.55 : 0.18)
            samples.append(level)
        }
        samples.append(0)
    }

    mutating func clear() { (pieces, samples, origin) = ([], [], 0) }
}
