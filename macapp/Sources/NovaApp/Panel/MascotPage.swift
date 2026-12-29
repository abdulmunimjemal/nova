import AppKit
import QuartzCore

/// The mascot, drawn with Core Animation layers. It looks and moves like novakit/ui/overlay/nova.html. With an avatar
/// chosen, that stands in the character's place (AvatarPage.swift) and moves the same way.
///
/// Nothing here runs frame by frame. Each moving property has a function of time. When something changes, the whole
/// movement until it comes to rest is worked out once, and steady motion becomes a repeating animation; the render
/// server plays both while the app sleeps.
final class MascotPage: NSView {
    /// Where the character is, from the top left of the view. Click through everywhere else.
    var character: CGRect {
        let t = now
        let s = scale(t), y = springs[.cy]!.value(t)
        let (half, above, height) = avatarArt == nil ? (40.0, 54.0, 92.0) : (44.0, 50.0, 104.0)
        return CGRect(x: (110 - half * s).rounded(), y: (y - above * s).rounded(), width: (2 * half * s).rounded(),
                      height: (height * s).rounded())
    }

    private(set) var state = MascotState.sleeping
    /// What Nova feels, if anything; `shownFeeling` says whether it is on the face.
    private(set) var feeling: Feeling?
    var shownFeeling: Feeling? { state == .sleeping || state == .error ? nil : feeling }
    private(set) var look = MascotLook()
    /// The avatar as it is drawn now, and the face it is moving from and to (AvatarPage.swift).
    private(set) var avatarArt: AvatarArt?
    var faceFrom, faceTo: AvatarFace?
    var faceName: String?
    var avatarMouth: CAShapeLayer?, avatarLids: [CAShapeLayer] = [], extraLayers: [String: CALayer] = [:]
    var blinkers: [CALayer] = []
    private var previousStable = MascotState.sleeping
    private var stateSince = 0.0
    private var springs = Dictionary(uniqueKeysWithValues: Param.allCases.map { ($0, $0.spring) })
    private var level = LevelEase()
    private var talk = TalkTrack()
    private var alarmText = ""
    private var isActive = false
    private var stateTask: Task<Void, Never>?
    private var captionTask: Task<Void, Never>?
    private var alarmTask: Task<Void, Never>?

    /// The tree of layers. `stage` counts from the top left, like the page.
    let root = CALayer()
    private let stage = CALayer()
    private var drivers: [Driver] = []
    private var shapes: [CAShapeLayer] = []

    init() {
        super.init(frame: CGRect(origin: .zero, size: MascotPlace.size))
        let canvas = NSView(frame: bounds)
        root.frame = bounds
        canvas.layer = root
        canvas.wantsLayer = true
        canvas.autoresizingMask = [.width, .height]
        canvas.setAccessibilityElement(false)
        addSubview(canvas)
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        build()
        paint()
        render(.all)
        CATransaction.commit()
    }

    required init?(coder: NSCoder) { nil }
    override var isFlipped: Bool { true }                    // the page counts from the top

    private var now: Double { CACurrentMediaTime() }

    /// Development: the layers keep moving in a covered window as they are.
    func drawsWhenCovered() {}

    /// Animations given to layers that are not on screen yet may be dropped; give them again.
    override func viewDidMoveToWindow() {
        super.viewDidMoveToWindow()
        guard window != nil else { return }
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        render(.all)
        isBlinking = false
        blink()
        CATransaction.commit()
    }

    override func viewDidChangeBackingProperties() {
        super.viewDidChangeBackingProperties()
        for shape in shapes { shape.contentsScale = window?.backingScaleFactor ?? 2 }
    }

    // MARK: What it is told

    /// Hand it some of: state, level, caption, alarm, mode, hover, drag, talk, feel, look.
    func apply(_ change: [String: JSONValue]) {
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        defer { CATransaction.commit() }
        let t = now
        var changed: Inputs = []
        if let value = change["level"]?.number, value.isFinite {
            let new = min(max(value, 0), 1)
            if new != level.target {
                level.aim(new, at: t)
                changed.insert(.level)
            }
        }
        if let name = change["state"]?.string, let new = MascotState(rawValue: name), set(new, at: t) {
            changed = .all
        }
        if let name = change["feel"]?.string, set(feeling: name, at: t) { changed = .all }
        for (key, param) in [("hover", Param.hover), ("drag", Param.drag)] {
            guard let on = change[key]?.bool, springs[param]!.target != (on ? 1 : 0) else { continue }
            springs[param]!.aim(on ? 1 : 0, at: t)
            changed = .all
        }
        if let mode = change["mode"]?.string, mode == "active" || mode == "passive", isActive != (mode == "active") {
            isActive = mode == "active"
            springs[.mode]!.aim(isActive ? 1 : 0, at: t)
            changed = .all
        }
        // Any sound Nova plays moves the mouth while it is awake: the reply, and short lines such as "Let me see".
        if let piece = change["talk"], state != .sleeping, let start = piece["in"]?.number,
           let every = piece["every"]?.number, case .array(let values)? = piece["levels"] {
            talk.add(start: t + start, every: every, levels: values.map { $0.number ?? 0 }, now: t)
            changed.insert(.talk)
        }
        if let value = change["look"], set(look: MascotLook(value)) { changed = .all }
        if !changed.isEmpty { render(changed) }
        if let caption = change["caption"] { show(caption: caption.string ?? "") }
        if let alarm = change["alarm"] { set(alarm: alarm.string ?? "") }
    }

    /// False when it already looks like this.
    private func set(look new: MascotLook) -> Bool {
        guard new != look else { return false }
        let redrawn = new.avatar != look.avatar
        look = new
        if redrawn { rebuild() } else { paint() }
        return true
    }

    /// The loudness of the voice the mouth follows at `time`, on the media clock.
    func talkLevel(at time: Double) -> Double { talk.value(time) }

    /// How far the mouth is open at `time`.
    func mouthOpen(at time: Double) -> Double { min(1, voiceOpen(at: time) + clamp(v(.gape, time))) }

    /// How far the voice alone has it open.
    func voiceOpen(at time: Double) -> Double {
        let voice = min(1, talk.value(time) * 1.15) * 0.85 * (1 - clamp(v(.hush, time)))
        let open = switch state {
        case .waking: max(voice, 0.35 * clamp(1 - (time - stateSince) / 0.9))
        case .error: max(voice, 0.08 + 0.05 * sin(time * 9))
        default: voice
        }
        return min(1, open)
    }

    /// Where a spring is at `time`, and starting one over from nothing, for the avatar's face.
    func progress(_ param: Param, _ time: Double) -> Double { v(param, time) }
    func restart(_ param: Param, at time: Double) {
        springs[param] = param.spring
        springs[param]!.aim(0, at: time - 60)
        springs[param]!.aim(1, at: time)
    }

    /// False when nothing about the state changed.
    private func set(_ new: MascotState, at t: Double) -> Bool {
        // Said again, only a problem shakes again.
        if new == state, new != .error { return false }
        let old = state
        stateTask?.cancel()
        stateTask = nil
        if new == .sleeping || new == .listening { talk.clear() }      // Nova stopped talking, or was stopped
        state = new
        stateSince = t
        if new == .sleeping {
            feeling = nil
            hearts.sublayers = nil
        }
        let popping = new == .waking || (old == .sleeping && new != .sleeping)
        aimAtTargets(at: t, popping: popping)
        if popping {
            springs[.squash]!.aim(0, at: t, bouncy: true, kick: -6)
            burstSparkles()
        }
        if new == .error { shake() }
        switch new {
        case .waking: after(0.95) { $0.apply(["state": "listening"]) }
        case .error:
            let back = previousStable == .error ? .listening : previousStable
            after(2.6) { $0.apply(["state": .string(back.rawValue)]) }
        default: previousStable = new
        }
        aimFace(at: t)
        blink()
        return true
    }

    /// The state's targets with the feeling's on top. What neither names goes back to zero.
    private func aimAtTargets(at t: Double, popping: Bool = false) {
        let own = state.targets
        var goals = own
        if let shownFeeling { goals.merge(shownFeeling.targets) { _, new in new } }
        for param in Param.feelingOnly where goals[param] == nil { goals[param] = 0 }
        for (param, goal) in goals where own[param] != nil || springs[param]!.target != goal {
            springs[param]!.aim(goal, at: t, bouncy: popping && (param == .cy || param == .sc))
        }
    }

    /// False when nothing changed. Unknown names are ignored, and nothing is felt asleep.
    private func set(feeling name: String, at t: Double) -> Bool {
        let new = Feeling(rawValue: name)
        guard new != nil || name.isEmpty, new != feeling, state != .sleeping || new == nil else { return false }
        feeling = new
        aimAtTargets(at: t)
        aimFace(at: t)
        if shownFeeling == .surprised { springs[.squash]!.aim(springs[.squash]!.target, at: t, bouncy: true, kick: -3.5) }
        if shownFeeling == .loving { floatHeart() }
        return true
    }

    private func after(_ seconds: Double, _ action: @escaping (MascotPage) -> Void) {
        stateTask = Task { [weak self] in
            try? await Task.sleep(for: .seconds(seconds))
            guard !Task.isCancelled, let self else { return }
            action(self)
        }
    }

    // MARK: Layers

    struct Inputs: OptionSet {
        let rawValue: Int
        static let spring = Inputs(rawValue: 1), level = Inputs(rawValue: 2), talk = Inputs(rawValue: 4)
        static let all: Inputs = [.spring, .level, .talk]
    }

    /// One property of one layer as a function of time.
    private struct Driver {
        let layer: CALayer
        let keyPath: String
        let inputs: Inputs
        /// How often it repeats once the springs rest, and whether it is worth running then.
        let period: (() -> Double)?
        let isLive: () -> Bool
        let value: (Double) -> Any
    }

    func drive(_ layer: CALayer, _ keyPath: String, _ inputs: Inputs = .spring, period: Double? = nil,
                       every: (() -> Double)? = nil, live: @escaping () -> Bool = { true },
                       _ value: @escaping (Double) -> Any) {
        drivers.append(Driver(layer: layer, keyPath: keyPath, inputs: inputs,
                              period: every ?? period.map { p in { p } }, isLive: live, value: value))
    }

    private func v(_ param: Param, _ t: Double) -> Double { springs[param]!.value(t) }
    private func target(_ param: Param) -> Double { springs[param]!.target }
    private func clamp(_ x: Double, _ low: Double = 0, _ high: Double = 1) -> Double { min(max(x, low), high) }
    private func wave(_ t: Double, _ period: Double) -> Double { sin(t * 2 * .pi / period) }

    /// The character's size, hover and lift included.
    private func scale(_ t: Double) -> Double { v(.sc, t) * (1 + 0.07 * v(.hover, t) + 0.05 * v(.drag, t)) }
    private func sleepiness(_ t: Double) -> Double { clamp(1 - (v(.sc, t) - 0.55) / 0.45) }
    /// How loud it is where that shows in the light: the mic while listening, Nova's own voice while speaking.
    private func heard(_ t: Double) -> Double {
        state == .listening ? level.value(t) : talk.value(t)
    }
    private func glow(_ t: Double) -> Double { clamp(v(.glow, t) + heard(t) * 0.6 + 0.45 * v(.hover, t), 0, 1.6) }
    private func eyeX(_ t: Double) -> Double { v(.lx, t) * 2.8 }
    private func eyeY(_ t: Double) -> Double { v(.ly, t) * 2.4 }

    /// A layer whose sublayers use the page's coordinates, turning and scaling about `point`.
    func group(in parent: CALayer, about point: CGPoint = .zero) -> CALayer {
        let layer = CALayer()
        layer.bounds = CGRect(origin: point, size: .zero)
        layer.position = point
        parent.addSublayer(layer)
        return layer
    }

    func shape(in parent: CALayer, _ path: CGPath? = nil, width: Double = 0) -> CAShapeLayer {
        let layer = CAShapeLayer()
        layer.path = path
        layer.fillColor = nil
        layer.lineWidth = width
        layer.contentsScale = 2
        parent.addSublayer(layer)
        shapes.append(layer)
        return layer
    }

    func image(in parent: CALayer, _ frame: CGRect) -> CALayer {
        let layer = CALayer()
        layer.frame = frame
        parent.addSublayer(layer)
        return layer
    }

    private static let haloBox = CGRect(x: 6, y: 12, width: 128, height: 120)
    private static let ringBox = CGRect(x: 20, y: 25, width: 100, height: 92)
    private static let shineBox = CGRect(x: 40, y: 36, width: 30, height: 26)
    private static let glowBox = CGRect(x: -10, y: -42, width: 160, height: 190)
    private static let bodyFrame = MascotArt.bodyBox.insetBy(dx: -2, dy: -2)
    private static let eyeBox = CGRect(x: -7, y: -9, width: 14, height: 18)
    private static let tipBox = CGRect(x: -11, y: -11, width: 22, height: 22)

    // Layers whose colours change with the alarm, or with what Nova does.
    private var halo = CALayer(), modeRing = CALayer(), shine = CALayer(), bodyImage = CALayer(), errBody = CALayer()
    private var under = CALayer(), tipHalo = CALayer(), alarmNear = CALayer(), alarmFar = CALayer()
    private var waveLines: [CAShapeLayer] = []
    private var stalk = CAShapeLayer(), tipStar = CAShapeLayer(), armL = CAShapeLayer(), armR = CAShapeLayer()
    private var cursor = CAShapeLayer(), cheeks: [CAShapeLayer] = [], brows: [CAShapeLayer] = []
    private var eyes: [(open: CALayer, dark: CALayer, lights: [CAShapeLayer], closed: CAShapeLayer)] = []
    private var mouth = CAShapeLayer(), tongue = CAShapeLayer(), tongueOut = CAShapeLayer(), sweat = CAShapeLayer()
    private var dotShapes: [CAShapeLayer] = [], zLetter = CAShapeLayer()
    private var shimmer = CAGradientLayer()
    private var shaker = CALayer(), sparkles = CALayer(), hearts = CALayer()
    private var arcs: [CAShapeLayer] = [], lids: [CAShapeLayer] = []
    private var captionLayer = CALayer()

    /// Every layer again, for another character.
    private func rebuild() {
        stage.sublayers = nil
        stage.removeFromSuperlayer()
        (drivers, shapes, waveLines, cheeks, brows, eyes, dotShapes, arcs, lids) = ([], [], [], [], [], [], [], [], [])
        (blinkers, avatarLids, extraLayers, avatarMouth) = ([], [], [:], nil)
        (faceFrom, faceTo, faceName, isBlinking) = (nil, nil, nil, false)
        // A layer that only one of the two characters has keeps no picture of the other's.
        (halo, modeRing, shine, bodyImage, errBody) = (CALayer(), CALayer(), CALayer(), CALayer(), CALayer())
        (under, tipHalo, alarmNear, alarmFar) = (CALayer(), CALayer(), CALayer(), CALayer())
        (stalk, tipStar, armL, armR, cursor) = (CAShapeLayer(), CAShapeLayer(), CAShapeLayer(), CAShapeLayer(), CAShapeLayer())
        (mouth, tongue, tongueOut, sweat, zLetter) = (CAShapeLayer(), CAShapeLayer(), CAShapeLayer(), CAShapeLayer(), CAShapeLayer())
        shimmer = CAGradientLayer()
        build()
        paint()
        render(.all)
        for shape in shapes { shape.contentsScale = window?.backingScaleFactor ?? 2 }
        if isAlarmed { pulseAlarm() }
        blink()
    }

    private func build() {
        avatarArt = look.avatar.flatMap { chosen in AvatarParts.shared.map { AvatarArt(parts: $0, look: chosen) } }
        aimFace(at: now)
        stage.frame = bounds
        stage.isGeometryFlipped = true
        root.insertSublayer(stage, at: 0)
        // The page's drawing starts 40 points left of its own zero.
        let drawing = group(in: stage)
        drawing.position = CGPoint(x: 40, y: 0)

        shaker = group(in: drawing)
        let place = group(in: shaker, about: CGPoint(x: 70, y: 70))
        place.allowsGroupOpacity = true
        drive(place, "position", [.spring, .talk], period: 1.6, live: { self.target(.bob) != 0 }) { t in
            CGPoint(x: 70, y: self.v(.cy, t) + self.v(.bob, t) * self.wave(t, 1.6) * 1.6 - self.talk.value(t) * 2.2)
        }
        drive(place, "opacity") { self.clamp(self.v(.op, $0)) }
        let wobble = group(in: place, about: CGPoint(x: 70, y: 70))
        drive(wobble, "transform.rotation.z", period: 2.2, live: { self.target(.wobble) != 0 }) { t in
            self.v(.wobble, t) * self.wave(t, 2.2) * 5 * .pi / 180
        }
        // A feeling's head tilt and its quick bounce.
        let tilted = group(in: wobble, about: CGPoint(x: 70, y: 80))
        drive(tilted, "transform.rotation.z") { self.v(.tilt, $0) * .pi / 180 }
        let hopping = group(in: tilted)
        drive(hopping, "position", period: 0.4, live: { self.target(.bounce) != 0 }) { t in
            CGPoint(x: 0, y: -abs(self.wave(t, 0.8)) * 3 * self.v(.bounce, t))
        }
        let lifted = group(in: hopping, about: CGPoint(x: 70, y: 70))
        drive(lifted, "transform.rotation.z", period: 0.9, live: { self.target(.drag) != 0 }) { t in
            self.v(.drag, t) * self.wave(t, 0.9) * 4 * .pi / 180
        }
        let whole = group(in: lifted, about: CGPoint(x: 70, y: 70))
        drive(whole, "transform", [.spring, .talk], period: 4.2) { t in
            let sleepy = self.sleepiness(t)
            let breath = self.wave(t, 4.2) * (0.022 * sleepy + 0.012 * (1 - sleepy))
            let squash = self.v(.squash, t) + breath + self.talk.value(t) * 0.05
            let s = self.scale(t)
            return CATransform3DMakeScale(s * (1 + squash), s * (1 - squash), 1)
        }

        // Red light around everything while there is a lasting problem.
        alarmNear = image(in: whole, Self.glowBox)
        alarmFar = image(in: whole, Self.glowBox)
        alarmNear.opacity = 0
        alarmFar.opacity = 0

        let haloAt = group(in: whole, about: CGPoint(x: 70, y: 72))
        halo = image(in: haloAt, avatarArt == nil ? Self.haloBox : Self.haloBox.insetBy(dx: -16, dy: -16))
        drive(haloAt, "opacity", .all) { (self.avatarArt == nil ? 0.12 : 0.36) + self.glow($0) * 0.32 }
        drive(haloAt, "transform", .all) { t in
            let extra = self.glow(t) * 4 + self.heard(t) * 6
            return CATransform3DMakeScale((38 + extra) / 40, (34 + extra) / 36, 1)
        }

        modeRing = image(in: whole, Self.ringBox)
        drive(modeRing, "opacity") { self.clamp(self.v(.mode, $0)) * (self.state == .sleeping ? 0.2 : 0.6) }

        buildWaves(in: whole)
        if let avatarArt {
            buildAvatar(in: whole, avatarArt)
            // What Nova works with is held beside the shoulder, as the mascot's hand holds it.
            buildCursor(in: group(in: whole))
        } else {
            buildAntenna(in: whole)
            buildArms(in: whole)
            buildBody(in: whole)
            let face = group(in: whole)
            drive(face, "position") { CGPoint(x: 0, y: -self.v(.chin, $0)) }
            buildFace(in: face)
        }

        // Thinking dots orbit above the head.
        let dots = group(in: whole)
        drive(dots, "opacity") { self.clamp(self.v(.dots, $0)) }
        for i in 0..<3 {
            let dot = shape(in: dots, width: 0.9)
            dotShapes.append(dot)
            let angle = { (t: Double) in t * 3.2 + Double(i) * 2 * .pi / 3 }
            let shows = { self.target(.dots) > 0 }
            drive(dot, "position", period: 2 * .pi / 3.2, live: shows) { t in
                CGPoint(x: 70 + cos(angle(t)) * 34, y: (self.avatarArt == nil ? 30 : 20) + sin(angle(t)) * 7)
            }
            drive(dot, "path", period: 2 * .pi / 3.2, live: shows) { t in
                let r = 2.7 + sin(angle(t)) * 0.8
                return MascotArt.ellipse(0, 0, r, r)
            }
            drive(dot, "opacity", period: 2 * .pi / 3.2, live: shows) { 0.7 + sin(angle($0)) * 0.3 }
        }

        // The sleeping z drifts up and grows.
        let z = group(in: whole)
        drive(z, "opacity") { self.clamp(self.v(.zzz, $0)) }
        let drift = group(in: z)
        let turning = group(in: drift, about: CGPoint(x: 100, y: 36))
        zLetter = shape(in: turning, MascotArt.letterZ)
        zLetter.position = avatarArt == nil ? CGPoint(x: 98, y: 40) : CGPoint(x: 105, y: 38)
        let zp = { (t: Double) in t.truncatingRemainder(dividingBy: 4.5) / 4.5 }
        let asleep = { self.target(.zzz) > 0 }
        drive(drift, "transform", period: 4.5, live: asleep) { CATransform3DMakeTranslation(zp($0) * 8, -zp($0) * 14, 0) }
        drive(turning, "transform.rotation.z", period: 4.5, live: asleep) { (-10 + zp($0) * 15) * .pi / 180 }
        drive(zLetter, "transform", period: 4.5, live: asleep) { t in
            let size = (11 + zp(t) * 6) / 13
            return CATransform3DMakeScale(size, size, 1)
        }
        drive(zLetter, "opacity", period: 4.5, live: asleep) { 0.75 * sin(min(1, zp($0) * 1.15) * .pi) }

        sparkles = group(in: whole)
        hearts = group(in: whole)

        captionLayer.anchorPoint = CGPoint(x: 0.5, y: 0.5)
        if captionLayer.superlayer == nil { captionLayer.opacity = 0 }
        stage.addSublayer(captionLayer)
    }

    private func buildWaves(in parent: CALayer) {
        let waves = group(in: parent)
        drive(waves, "opacity") { self.clamp(self.v(.waves, $0)) }
        let curves = [MascotArt.curve((27, 64), (20, 74), (27, 84)), MascotArt.curve((19, 58), (9, 74), (19, 90)),
                      MascotArt.curve((113, 64), (120, 74), (113, 84)), MascotArt.curve((121, 58), (131, 74), (121, 90))]
        for (i, path) in curves.enumerated() {
            let outer = i % 2 == 1, side = i < 2 ? -1.0 : 1.0
            let moved = group(in: waves)
            let line = shape(in: moved, path, width: outer ? 2.2 : 2.6)
            line.lineCap = .round
            waveLines.append(line)
            let loud = { (t: Double) in self.clamp(self.level.value(t) * 1.4) }
            // An avatar is wider than the mascot: its sound waves start further out.
            let room = avatarArt == nil ? 0.0 : 13
            drive(moved, "position", [.spring, .level]) { CGPoint(x: side * (room + loud($0) * 3.5), y: 0) }
            drive(line, "opacity", [.spring, .level], period: .pi / 2,
                  live: { !outer && self.target(.waves) > 0 }) { t in
                outer ? self.clamp(loud(t) * 1.3 - 0.15) * 0.8
                    : min(1, 0.25 + loud(t) * 0.75 + (0.5 + 0.5 * sin(t * 4)) * 0.08)
            }
        }
    }

    private func buildAntenna(in parent: CALayer) {
        let antenna = group(in: parent, about: CGPoint(x: 70, y: 38))
        drive(antenna, "transform.rotation.z") { self.v(.droop, $0) * 28 * .pi / 180 }
        stalk = shape(in: antenna, MascotArt.shape((70, 38), [[70, 30, 72, 24, 75, 19]], closed: false), width: 2.4)
        stalk.lineCap = .round
        let tip = group(in: antenna)
        tip.position = CGPoint(x: 75, y: 17)
        drive(tip, "transform", .all, period: 2 * .pi / 12, live: { self.state == .acting }) { t in
            var size = 0.9 + self.glow(t) * 0.25 + self.heard(t) * 0.7
            if self.state == .acting { size *= 0.85 + 0.25 * (0.5 + 0.5 * sin(t * 12)) }
            return CATransform3DMakeScale(size, size, 1)
        }
        let spin = group(in: tip)
        drive(spin, "transform.rotation.z", every: { self.state == .thinking ? 3 : 14.4 },
              live: { self.look.tip == .star }) { t in
            self.look.tip != .star ? 0 : t * (self.state == .thinking ? 120 : 25) * .pi / 180
        }
        tipHalo = image(in: spin, Self.tipBox)
        drive(tipHalo, "opacity", .all) { self.clamp(0.2 + self.glow($0) * 0.5 + self.heard($0) * 0.8) }
        tipStar = shape(in: spin, MascotArt.star, width: 0.6)
        drive(tipStar, "fillColor") { t in
            self.kept(RGB(0xffe27a).mix(RGB(0x7eecff), self.clamp(self.v(.act, t)))
                .mix(RGB(0xff7a96), self.clamp(self.v(.err, t)))).cg()
        }
    }

    private func buildArms(in parent: CALayer) {
        let leftAt = group(in: parent, about: CGPoint(x: 36, y: 84))
        armL = shape(in: leftAt, MascotArt.ellipse(36, 84, 5, 7.5))
        drive(leftAt, "transform.rotation.z", [.spring, .talk]) { t in
            (25 + sin(t * 5) * 8 * self.talk.value(t)) * .pi / 180
        }
        buildCursor(in: group(in: parent))
    }

    /// The hand that works, with the pointer in it. The avatar shows the pointer without the hand.
    private func buildCursor(in right: CALayer) {
        let clicking = group(in: right)
        let press = { (t: Double) -> Double in
            let phase = t.truncatingRemainder(dividingBy: 0.9) / 0.9
            return phase < 0.18 ? sin(phase / 0.18 * .pi) : 0
        }
        let working = { self.target(.act) > 0 }
        drive(right, "position") { CGPoint(x: 0, y: -self.clamp(self.v(.act, $0)) * 3) }
        drive(clicking, "position", period: 0.9, live: working) { CGPoint(x: 0, y: press($0) * 1.2) }
        if avatarArt == nil { armR = shape(in: clicking, MascotArt.ellipse(104, 84, 5, 7.5, turned: -25)) }
        let held = group(in: clicking)
        drive(held, "opacity") { self.clamp(self.v(.act, $0)) }
        drive(held, "position") { CGPoint(x: 103 - (1 - self.clamp(self.v(.act, $0))) * 6, y: self.avatarArt == nil ? 85 : 100) }
        cursor = shape(in: held, MascotArt.cursor, width: 1.2)
        cursor.lineJoin = .round
        drive(cursor, "position", period: 0.9, live: working) { CGPoint(x: 0, y: -press($0) * 1.5) }
        drive(cursor, "transform", period: 0.9, live: working) { t in
            let size = 0.95 - press(t) * 0.12
            return CATransform3DScale(CATransform3DMakeRotation(-12 * .pi / 180, 0, 0, 1), size, size, 1)
        }
    }

    private func buildBody(in parent: CALayer) {
        bodyImage = image(in: parent, Self.bodyFrame)
        errBody = image(in: parent, Self.bodyFrame)
        drive(errBody, "opacity") { self.clamp(self.v(.err, $0) * 0.85) }

        // While Nova works, a shine sweeps over the body.
        let clip = CALayer()
        clip.frame = CGRect(x: 0, y: 0, width: 140, height: 140)
        parent.addSublayer(clip)
        let mask = shape(in: clip, MascotArt.body)
        mask.fillColor = CGColor(gray: 0, alpha: 1)
        mask.removeFromSuperlayer()
        clip.mask = mask
        drive(clip, "opacity") { self.clamp(self.v(.act, $0)) * 0.9 }
        let skew = group(in: clip)
        skew.setAffineTransform(CGAffineTransform(a: 1, b: 0, c: tan(-18 * .pi / 180), d: 1, tx: 0, ty: 0))
        shimmer.anchorPoint = .zero
        shimmer.bounds = CGRect(x: 0, y: 0, width: 22, height: 100)
        shimmer.startPoint = CGPoint(x: 0, y: 0.5)
        shimmer.endPoint = CGPoint(x: 1, y: 0.5)
        skew.addSublayer(shimmer)
        drive(shimmer, "position", period: 1.5, live: { self.target(.act) > 0 }) { t in
            CGPoint(x: 10 + 140 * t.truncatingRemainder(dividingBy: 1.5) / 1.5, y: 20)
        }

        // The shade at the foot, the rim and the highlight lie over the shine.
        under = image(in: parent, Self.bodyFrame)
        shine = image(in: parent, Self.shineBox)
    }

    private func buildFace(in parent: CALayer) {
        for x in [48.5, 91.5] {
            let cheek = shape(in: parent, MascotArt.ellipse(0, 0, 5.2, 3.1))
            cheek.position = CGPoint(x: x, y: 83)
            cheeks.append(cheek)
            drive(cheek, "opacity", [.spring, .talk]) { t in
                let plain = 0.45 + self.clamp(self.v(.smile, t)) * 0.2 + self.talk.value(t) * 0.2
                return min(1, plain + self.clamp(self.v(.blush, t)) * 0.45) * (1 - self.sleepiness(t) * 0.3)
            }
            drive(cheek, "transform") { t in
                let size = 1 + self.clamp(self.v(.blush, t)) * 0.45
                return CATransform3DMakeScale(size, size, 1)
            }
        }

        let browGroup = group(in: parent)
        drive(browGroup, "opacity") { self.clamp(self.v(.browOp, $0)) }
        for side in [-1.0, 1.0] {
            let brow = shape(in: browGroup, width: 2)
            brow.lineCap = .round
            brows.append(brow)
            drive(brow, "path") { t in
                let ex = self.eyeX(t), eo = self.clamp(self.v(.eye, t), 0, 1.3), bt = self.v(.brow, t)
                let lift = self.v(.browLift, t) + (side > 0 ? self.v(.browRight, t) : 0)
                let by = 60.5 + self.eyeY(t) * 0.5 - max(0, eo - 1) * 6 - lift
                let arch = self.v(.arch, t) + (side > 0 ? self.v(.browRight, t) * 0.4 : 0)
                let inner = -bt * 2.6, outer = bt * 1.2
                let ends = side < 0 ? (by + outer, by + inner) : (by + inner, by + outer)
                let x = side < 0 ? 52.0 : 77.0
                return MascotArt.curve((x + ex, ends.0), (x + 5.5 + ex, by - 1.4 - arch + (inner + outer) / 2), (x + 11 + ex, ends.1))
            }
        }

        for x in [58.0, 82.0] {
            let eye = group(in: parent)
            drive(eye, "position", period: 2 * .pi / 0.7, live: { self.state != .sleeping }) { t in
                let sway = sin(t * 0.7) * 0.05 * (1 - self.sleepiness(t)) * 2.8
                return CGPoint(x: x + self.eyeX(t) + sway, y: 73 + self.eyeY(t))
            }
            let open = group(in: eye)
            drive(open, "transform") { t in
                let eo = self.clamp(self.v(.eye, t), 0, 1.3), wide = 1 + max(0, eo - 1) * 0.8
                let squeezed = 1 - self.clamp(self.v(.arc, t)) * 0.8
                return CATransform3DMakeScale(wide, max(0.04, eo * squeezed) * wide, 1)
            }
            drive(open, "opacity") { t in
                self.clamp(self.clamp(self.v(.eye, t), 0, 1.3) * 4 - 0.2) * (1 - self.clamp(self.v(.arc, t)))
            }
            let blinking = group(in: open)
            let dark = image(in: blinking, Self.eyeBox)
            let lights = group(in: blinking)
            drive(lights, "transform") { t in
                let size = 1 - self.clamp(self.v(.err, t)) * 0.25
                let at = CATransform3DMakeTranslation(self.v(.lx, t) * 0.9, self.v(.ly, t) * 0.9, 0)
                return CATransform3DScale(at, size, size, 1)
            }
            let big = shape(in: lights, MascotArt.ellipse(-2.2, -3.4, 2.7, 2.7))
            let small = shape(in: lights, MascotArt.ellipse(2.4, 3.0, 1.2, 1.2))
            small.opacity = 0.9
            let closed = shape(in: eye, MascotArt.curve((-6, 0), (0, 5), (6, 0)), width: 2)
            closed.lineCap = .round
            drive(closed, "opacity") { self.clamp(1 - self.clamp(self.v(.eye, $0), 0, 1.3) * 4) }
            // Happy closed eyes, curving up, and the flat lid of half closed ones.
            let arc = shape(in: eye, MascotArt.curve((-6.2, 2.4), (0, -8), (6.2, 2.4)), width: 2.6)
            arc.lineCap = .round
            drive(arc, "opacity") { self.clamp(self.v(.arc, $0)) }
            arcs.append(arc)
            let lid = shape(in: eye, MascotArt.curve((-7, 1.2), (0, -3), (7, 1.2)), width: 2.2)
            lid.lineCap = .round
            drive(lid, "opacity") { self.clamp(self.v(.lid, $0)) }
            drive(lid, "position") { CGPoint(x: 0, y: -8.4 * self.clamp(self.v(.eye, $0), 0, 1.3) + 0.6) }
            lids.append(lid)
            eyes.append((open, dark, [big, small], closed))
            blinkers.append(blinking)
        }
        buildMouth(in: parent)
    }

    private func buildMouth(in parent: CALayer) {
        let path = { (t: Double) -> CGPath in
            let err = self.v(.err, t), ex = self.eyeX(t), ey = self.eyeY(t)
            let open = self.mouthOpen(at: t), smile = self.v(.smile, t), purse = self.clamp(self.v(.purse, t))
            let cx = 70 + ex * 0.6 + purse * 3 + self.v(.mouthSide, t), cy = 87.5 + ey * 0.4
            let half = self.v(.mw, t) + open * 1.2
            if self.state == .error || err > 0.3 {
                return Mouth.worried(cx: cx, cy: cy, w: half, s: smile * 3.2 * self.clamp(err),
                                     wob: sin(t * 14) * 0.8, open: open)
            }
            let mouth = Mouth(cx: cx, cy: cy, half: half, smile: smile, open: open, purse: purse).path
            // A lopsided smile is the same mouth, turned a little about its middle.
            let turn = self.v(.smirk, t) * .pi / 180
            guard turn != 0 else { return mouth }
            var about = CGAffineTransform(translationX: cx, y: cy).rotated(by: -turn).translatedBy(x: -cx, y: -cy)
            return mouth.copy(using: &about) ?? mouth
        }
        // Only a problem keeps the mouth moving by itself; its two wobbles come round together after 2 pi seconds.
        let worried = { self.state == .error }
        mouth = shape(in: parent, width: 1.8)
        mouth.lineJoin = .round
        mouth.lineCap = .round
        drive(mouth, "path", [.spring, .talk], period: 2 * .pi, live: worried, path)

        let clip = CALayer()
        clip.frame = CGRect(x: 0, y: 0, width: 140, height: 140)
        parent.addSublayer(clip)
        let mask = shape(in: clip)
        mask.fillColor = CGColor(gray: 0, alpha: 1)
        mask.removeFromSuperlayer()
        clip.mask = mask
        drive(mask, "path", [.spring, .talk], period: 2 * .pi, live: worried, path)
        drive(clip, "opacity", [.spring, .talk]) { self.clamp(self.mouthOpen(at: $0) * 3) }
        tongue = shape(in: clip, MascotArt.ellipse(0, 0, 4.6, 3.4))
        drive(tongue, "position", [.spring, .talk]) { t in
            CGPoint(x: 70 + self.eyeX(t) * 0.6 + self.clamp(self.v(.purse, t)) * 3 + self.v(.mouthSide, t),
                    y: 87.5 + self.eyeY(t) * 0.4 + 3 + self.mouthOpen(at: t) * 10)
        }

        tongueOut = shape(in: parent, MascotArt.tongueOut, width: 0.6)
        drive(tongueOut, "opacity") { self.clamp(self.v(.tongueOut, $0)) }
        drive(tongueOut, "position", period: 2 * .pi / 3, live: { self.target(.tongueOut) > 0 }) { t in
            CGPoint(x: self.eyeX(t) * 0.6, y: self.eyeY(t) * 0.4 + sin(t * 3) * 0.3)
        }

        sweat = shape(in: parent, MascotArt.sweat, width: 0.7)
        drive(sweat, "opacity") { self.clamp(self.v(.sweat, $0)) }
        drive(sweat, "position", period: 2 * .pi / 3, live: { self.target(.sweat) > 0 }) { t in
            CGPoint(x: 0, y: (1 - self.clamp(self.v(.sweat, t))) * -4 + sin(t * 3) * 0.6)
        }
    }

    // MARK: Colours

    private var isAlarmed: Bool { !alarmText.isEmpty }
    /// Every violet part goes through here. A problem looks the same in every colour: the red is made from violet.
    private func tint(_ rgb: RGB) -> RGB { isAlarmed ? rgb.alarmed : look.recolour(rgb) }
    /// The parts that keep their own colour in every look: cheeks, tongue, hearts, the light on the antenna.
    private func kept(_ rgb: RGB) -> RGB { isAlarmed ? rgb.alarmed : rgb }
    private func colour(_ rgb: RGB, _ alpha: Double = 1) -> CGColor { tint(rgb).cg(alpha) }

    private func haloPicture() -> CGImage? {
        let purple = RGB(159 / 255, 134 / 255, 1), cyan = RGB(110 / 255, 220 / 255, 1)
        let pink = RGB(1, 120 / 255, 150 / 255)
        // What Nova does keeps its own colour; only the resting violet follows the look.
        let resting = avatarArt == nil ? look.recolour(purple) : purple
        let color = kept(resting.mix(cyan, target(.act) * 0.6).mix(pink, clamp(target(.err))))
        // An avatar is larger than the mascot's body, and its light reaches as far past it.
        let avatar = avatarArt != nil
        return MascotArt.blurred(avatar ? Self.haloBox.insetBy(dx: -16, dy: -16) : Self.haloBox, color: color,
                                 sigma: avatar ? 9 : 7) {
            $0.addPath(MascotArt.ellipse(70, 72, avatar ? 43 : 40, avatar ? 43 : 36))
            $0.fillPath()
        }
    }
    private var haloKind = ""

    /// The halo takes the colour of what Nova does; one picture at a time, faded over.
    private func colourHalo() {
        let kind = "\(target(.act)) \(target(.err)) \(isAlarmed)"
        guard kind != haloKind else { return }
        if !haloKind.isEmpty {
            let fade = CABasicAnimation(keyPath: "contents")
            fade.fromValue = halo.contents
            fade.duration = 0.35
            halo.add(fade, forKey: "fade")
        }
        haloKind = kind
        halo.contents = haloPicture()
    }

    /// Every colour and picture that does not move. Made again only when the alarm comes or goes.
    private func paint() {
        haloKind = ""
        colourHalo()
        modeRing.contents = MascotArt.blurred(Self.ringBox, color: kept(RGB(0x7fe3d0)), sigma: 1.2, scale: 4) {
            $0.addPath(MascotArt.ellipse(70, 71, 43, 39))
            $0.setLineWidth(2.2)
            $0.strokePath()
        }
        for line in waveLines { line.strokeColor = colour(RGB(0xc9bbff)) }
        cursor.fillColor = colour(RGB(0xffffff))
        cursor.strokeColor = colour(RGB(0x1b1540))
        for dot in dotShapes {
            dot.fillColor = colour(RGB(0xf3efff))
            dot.strokeColor = colour(RGB(0x6a57e6))
        }
        zLetter.fillColor = colour(RGB(avatarArt == nil ? 0xd9d0ff : 0x8b74f0))
        if avatarArt == nil { paintMascot() }
    }

    private func paintMascot() {
        stalk.strokeColor = colour(RGB(0x8a77f2))
        tipStar.strokeColor = kept(RGB(0xfff6cf)).cg()
        tipStar.path = switch look.tip {
        case .star: MascotArt.star
        case .heart: MascotArt.tipHeart
        case .dot: MascotArt.tipDot
        case .bare: nil
        }
        tipHalo.isHidden = look.tip == .bare
        let tipGlow = MascotArt.gradient([(0, kept(RGB(0xfff3b0)), 1), (0.45, kept(RGB(0xffd76a)), 0.55),
                                          (1, kept(RGB(0xffd76a)), 0)])
        tipHalo.contents = MascotArt.picture(Self.tipBox) { c in
            MascotArt.radial(c, in: MascotArt.ellipse(0, 0, 11, 11), box: Self.tipBox, at: CGPoint(x: 0.5, y: 0.5),
                             radius: 0.5, tipGlow)
        }
        armL.fillColor = colour(RGB(0x8f7df5))
        armR.fillColor = armL.fillColor

        func body(_ stops: [(Double, Int)], _ shade: (RGB) -> RGB) -> CGImage? {
            let gradient = MascotArt.gradient(stops.map { ($0.0, shade(RGB($0.1)), 1) })
            return MascotArt.picture(Self.bodyFrame) {
                MascotArt.radial($0, in: MascotArt.body, box: MascotArt.bodyBox, at: CGPoint(x: 0.36, y: 0.28),
                                 radius: 0.8, gradient)
            }
        }
        bodyImage.contents = body([(0, 0xfbf8ff), (0.28, 0xd4c8ff), (0.62, 0x9d8cfb), (1, 0x6a57e6)], tint)
        errBody.contents = body([(0, 0xfff6f6), (0.3, 0xffc9d2), (0.65, 0xff8fa6), (1, 0xe2557a)], kept)
        shimmer.colors = [colour(RGB(0xffffff), 0), colour(RGB(0xffffff), 0.65), colour(RGB(0xffffff), 0)]
        under.contents = MascotArt.picture(Self.bodyFrame) { c in
            c.saveGState()
            c.addPath(MascotArt.body)
            c.clip()
            c.addPath(MascotArt.ellipse(70, 112, 40, 14))
            c.setFillColor(colour(RGB(0x5a46d6), 0.22))
            c.fillPath()
            c.restoreGState()
            c.addPath(MascotArt.body)
            c.setStrokeColor(colour(RGB(0xffffff), 0.38))
            c.setLineWidth(1)
            c.strokePath()
        }
        shine.contents = MascotArt.blurred(Self.shineBox, color: tint(RGB(0xffffff)), sigma: 1.2, scale: 4) {
            $0.setAlpha(0.55)
            $0.addPath(MascotArt.ellipse(55, 49, 9, 5, turned: -24))
            $0.fillPath()
        }

        for cheek in cheeks {
            cheek.fillColor = kept(RGB(0xff8cb6)).cg()
            cheek.isHidden = !look.cheeks
        }
        for brow in brows { brow.strokeColor = colour(RGB(0x3a2c86)) }
        let eyeShade = MascotArt.gradient([(0, tint(RGB(0x1b1540)), 1), (1, tint(RGB(0x4a3ab4)), 1)])
        let eye = MascotArt.picture(Self.eyeBox, scale: 6) {
            MascotArt.linear($0, in: MascotArt.ellipse(0, 0, 6.4, 8.4), from: CGPoint(x: 0, y: -8.4),
                             to: CGPoint(x: 0, y: 8.4), eyeShade)
        }
        for parts in eyes {
            parts.dark.contents = eye
            for light in parts.lights { light.fillColor = colour(RGB(0xffffff)) }
            parts.closed.strokeColor = colour(RGB(0x2b2163))
        }
        for line in arcs + lids { line.strokeColor = colour(RGB(0x2b2163)) }
        mouth.fillColor = colour(RGB(0x2a1f66))
        mouth.strokeColor = mouth.fillColor
        tongue.fillColor = kept(RGB(0xff7fa8)).cg()
        tongueOut.fillColor = tongue.fillColor
        tongueOut.strokeColor = kept(RGB(0xe0507f)).cg()
        sweat.fillColor = kept(RGB(0xbfe8ff)).cg()
        sweat.strokeColor = kept(RGB(0xffffff)).cg()
    }

    // MARK: Movement

    /// Work out what moves from now until everything rests, and what repeats after that.
    private func render(_ changed: Inputs) {
        let t = now
        let settled = max(t, springs.values.map(\.rest).max() ?? t, state == .waking ? stateSince + 0.9 : 0)
        let isAsleep = state == .sleeping
        if changed.contains(.spring) { colourHalo() }
        for (index, driver) in drivers.enumerated() where !driver.inputs.isDisjoint(with: changed) {
            let moving = "move\(index)", repeating = "loop\(index)"
            // It moves until the springs rest, and as long as what else it listens to.
            let end = max(settled, driver.inputs.contains(.level) ? level.rest : 0,
                          driver.inputs.contains(.talk) ? talk.end : 0)
            let span = end - t
            driver.layer.removeAnimation(forKey: moving)
            driver.layer.removeAnimation(forKey: repeating)
            driver.layer.setValue(driver.value(t + span), forKeyPath: driver.keyPath)
            if span > 1.0 / 60 {
                let count = max(2, Int((span * (span > 3 ? 30 : 60)).rounded(.up)) + 1)
                let values = (0..<count).map { driver.value(t + span * Double($0) / Double(count - 1)) }
                if differ(values) {
                    add(values, to: driver.layer, key: moving, keyPath: driver.keyPath, duration: span,
                        rate: isAsleep && changed == .level ? 10 : 60)
                }
            }
            guard let period = driver.period?(), driver.isLive() else { continue }
            let rate: Float = isAsleep ? 10 : 30
            // Start on a whole turn past the end, so the springs are at rest in every sample.
            let base = (end / period).rounded(.up) * period
            let count = min(420, max(12, Int(period * Double(rate)))) + 1
            let values = (0..<count).map { driver.value(base + period * Double($0) / Double(count - 1)) }
            guard differ(values) else { continue }
            add(values, to: driver.layer, key: repeating, keyPath: driver.keyPath, duration: period, rate: rate) {
                $0.beginTime = driver.layer.convertTime(t + span, from: nil)
                $0.timeOffset = (t + span).truncatingRemainder(dividingBy: period)
                $0.repeatCount = .infinity
            }
        }
    }

    private func differ(_ values: [Any]) -> Bool {
        let first = values[0] as AnyObject
        return values.contains { !CFEqual(first, $0 as AnyObject) }
    }

    private func add(_ values: [Any], to layer: CALayer, key: String, keyPath: String, duration: Double, rate: Float,
                     _ set: (CAKeyframeAnimation) -> Void = { _ in }) {
        let animation = CAKeyframeAnimation(keyPath: keyPath)
        animation.values = values
        animation.duration = duration
        animation.preferredFrameRateRange = CAFrameRateRange(minimum: min(rate, 10), maximum: rate, preferred: rate)
        set(animation)
        layer.add(animation, forKey: key)
    }

    private var isBlinking = false

    /// Blinks now and then while the eyes are open: one long repeating round, two to six seconds apart.
    private func blink() {
        let shouldBlink = state != .sleeping
        guard shouldBlink != isBlinking else { return }
        isBlinking = shouldBlink
        var times: [NSNumber] = [0], values: [Double] = [1], at = 3.0
        let round = 60.0
        while shouldBlink, at < round - 1 {
            for (offset, value) in [(0.0, 1.0), (0.08, 0.04), (0.16, 1.0)] {
                times.append(NSNumber(value: (at + offset) / round))
                values.append(value)
            }
            at += Double.random(in: 0..<1) < 0.2 ? 0.41 : 2.36 + .random(in: 0..<3.6)
        }
        times.append(1)
        values.append(1)
        for eye in blinkers {
            eye.removeAnimation(forKey: "blink")
            if shouldBlink {
                add(values, to: eye, key: "blink", keyPath: "transform.scale.y", duration: round, rate: 30) {
                    $0.keyTimes = times
                    $0.repeatCount = .infinity
                }
            }
        }
    }

    /// A problem shakes the head once.
    private func shake() {
        let values = (0...33).map { i -> Double in
            let t = Double(i) / 60
            return i == 33 ? 0 : sin(t * 44) * 3.2 * (1 - t / 0.55)
        }
        add(values, to: shaker, key: "shake", keyPath: "position.x", duration: 0.55, rate: 60) { $0.isAdditive = true }
    }

    /// Sparkles that fly out when Nova wakes up.
    private func burstSparkles() {
        sparkles.sublayers = nil
        let t = now
        for i in 0..<7 {
            let spark = CAShapeLayer()
            spark.path = MascotArt.spark
            spark.fillColor = kept(RGB(0xfff2a8)).cg()
            spark.contentsScale = 2
            spark.opacity = 0
            sparkles.addSublayer(spark)
            let angle = -Double.pi / 2 + Double(i - 3) * 0.42 + .random(in: -0.1..<0.1)
            let speed = Double.random(in: 16..<30), turn = Double.random(in: 0..<90), life = 0.75
            let steps = (0...45).map { Double($0) / 45 }
            let places = steps.map { k -> CGPoint in
                let far = 30 + speed * (1 - pow(1 - k, 3))
                return CGPoint(x: 70 + cos(angle) * far, y: 66 + sin(angle) * far * 0.75)
            }
            let shapes = steps.map { k -> CATransform3D in
                let size = 1.3 * (1 - k * 0.6)
                return CATransform3DScale(CATransform3DMakeRotation((turn + k * life * 300) * .pi / 180, 0, 0, 1), size, size, 1)
            }
            for (keyPath, values) in [("position", places as [Any]), ("transform", shapes), ("opacity", steps.map { 1 - $0 })] {
                add(values, to: spark, key: keyPath, keyPath: keyPath, duration: life, rate: 60) {
                    $0.beginTime = spark.convertTime(t + Double(i) * 0.015, from: nil)
                }
            }
        }
    }

    /// One heart that floats up from beside the head and fades.
    private func floatHeart() {
        hearts.sublayers = nil
        let t = now, life = 1.6
        let heart = CAShapeLayer()
        heart.path = MascotArt.heart
        heart.fillColor = kept(RGB(0xff8cb6)).cg()
        heart.strokeColor = kept(RGB(0xffffff)).cg()
        heart.lineWidth = 1.2
        heart.contentsScale = 2
        heart.opacity = 0
        hearts.addSublayer(heart)
        let steps = (0...96).map { Double($0) / 96 }
        let places = steps.map { k in
            CGPoint(x: 107 + 7 * k + sin(k * 7) * 2, y: 52 - 30 * (1 - pow(1 - k, 2)))
        }
        let sizes = steps.map { k -> CATransform3D in
            let size = 0.5 + min(1, k * 5) * 0.6 + k * 0.15
            return CATransform3DMakeScale(size, size, 1)
        }
        let shows = steps.map { min(1, $0 * 8) * min(1, (1 - $0) * 2.5) }
        for (keyPath, values) in [("position", places as [Any]), ("transform", sizes), ("opacity", shows)] {
            add(values, to: heart, key: keyPath, keyPath: keyPath, duration: life, rate: 60) {
                $0.beginTime = heart.convertTime(t, from: nil)
            }
        }
    }

    // MARK: Words

    private func show(caption raw: String) {
        captionTask?.cancel()
        captionTask = nil
        var text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return fadeCaption(in: false) }
        if text.utf16.count > 60 { text = String(text.prefix(59)) + "\u{2026}" }
        let made = MascotArt.caption(text, scale: max(3, window?.backingScaleFactor ?? 2))
        captionLayer.bounds = CGRect(origin: .zero, size: made.size).insetBy(dx: -14, dy: -14)
        captionLayer.position = CGPoint(x: 110, y: 110 + made.size.height / 2)
        captionLayer.contents = made.image
        fadeCaption(in: true)
        let seconds = 3.2 + Double(text.utf16.count) * 0.045
        captionTask = Task { [weak self] in
            try? await Task.sleep(for: .seconds(seconds))
            if !Task.isCancelled { self?.fadeCaption(in: false) }
        }
    }

    private func fadeCaption(in shows: Bool) {
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        defer { CATransaction.commit() }
        let hidden = CATransform3DScale(CATransform3DMakeTranslation(0, -4, 0), 0.92, 0.92, 1)
        let now = captionLayer.presentation()
        let opacity = CABasicAnimation(keyPath: "opacity")
        opacity.fromValue = shows ? 0 : now?.opacity ?? captionLayer.opacity
        opacity.duration = 0.26
        opacity.timingFunction = CAMediaTimingFunction(name: .default)
        let move = CABasicAnimation(keyPath: "transform")
        move.fromValue = shows ? hidden : now?.transform ?? captionLayer.transform
        move.duration = 0.36
        move.timingFunction = CAMediaTimingFunction(controlPoints: 0.2, 1.4, 0.4, 1)
        captionLayer.opacity = shows ? 1 : 0
        captionLayer.transform = shows ? CATransform3DIdentity : hidden
        captionLayer.add(opacity, forKey: "opacity")
        captionLayer.add(move, forKey: "move")
    }

    /// A lasting problem: red until it is fixed, and said again every few seconds.
    private func set(alarm text: String) {
        let was = isAlarmed
        alarmText = text
        if was != isAlarmed {
            CATransaction.begin()
            CATransaction.setDisableActions(true)
            paint()
            render(.all)
            pulseAlarm()
            CATransaction.commit()
            alarmTask?.cancel()
            alarmTask = isAlarmed ? Task { [weak self] in
                while !Task.isCancelled {
                    try? await Task.sleep(for: .seconds(6))
                    if !Task.isCancelled, let self { show(caption: alarmText) }
                }
            } : nil
        }
        if isAlarmed { show(caption: text) }
    }

    private func pulseAlarm() {
        for (layer, sigma, low, high) in [(alarmNear, 2.0, 1.0, 0.0), (alarmFar, 14.0, 0.0, 1.0)] {
            layer.removeAnimation(forKey: "pulse")
            layer.opacity = isAlarmed ? Float(low) : 0
            layer.contents = isAlarmed ? MascotArt.blurred(Self.glowBox, color: RGB(0xff3b3b), sigma: sigma) { c in
                for path in avatarArt != nil ? avatarSilhouette
                        : [MascotArt.body, MascotArt.ellipse(36, 84, 5, 7.5, turned: 25),
                           MascotArt.ellipse(104, 84, 5, 7.5, turned: -25), MascotArt.ellipse(75, 17, 6, 6)] {
                    c.addPath(path)
                    c.fillPath()
                }
            } : nil
            guard isAlarmed else { continue }
            add([low, high, low], to: layer, key: "pulse", keyPath: "opacity", duration: 1.4, rate: 30) {
                $0.timingFunctions = [CAMediaTimingFunction(name: .easeInEaseOut), CAMediaTimingFunction(name: .easeInEaseOut)]
                $0.repeatCount = .infinity
            }
        }
    }
}
