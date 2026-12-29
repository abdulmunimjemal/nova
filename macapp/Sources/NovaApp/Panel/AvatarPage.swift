import AppKit
import QuartzCore

/// The avatar in the mascot's place. It hovers, breathes, tilts and lights up by the same springs as the mascot
/// (MascotPage); here are only its own layers, and the face that moves from one feeling's shapes to the next.
extension MascotPage {
    /// Where the 200 point drawing sits on the page: this point of it on that point of the page, at this size.
    static let avatarMiddle = CGPoint(x: 100, y: 100), avatarAt = CGPoint(x: 70, y: 74)
    static let avatarScale = 0.54

    /// The outline for the red light of a lasting problem, on the page.
    var avatarSilhouette: [CGPath] {
        guard let art = avatarArt else { return [] }
        var place = CGAffineTransform(translationX: Self.avatarAt.x, y: Self.avatarAt.y)
            .scaledBy(x: Self.avatarScale, y: Self.avatarScale)
            .translatedBy(x: -Self.avatarMiddle.x, y: -Self.avatarMiddle.y)
        return (art.shapes("face") + art.shapes("bust").prefix(2)).filter { $0.fill != nil }
            .compactMap { AvatarParts.path($0.d)?.copy(using: &place) }
    }

    /// The face it is heading for: the feeling's, else the state's.
    var avatarFaceName: String? {
        guard let parts = avatarArt?.parts else { return nil }
        return shownFeeling.map(\.rawValue) ?? parts.states[state.rawValue]
    }

    /// The face at `time`: on the way between two, with the mouth as the voice has it.
    func avatarFace(at time: Double) -> AvatarFace? {
        guard let parts = avatarArt?.parts, let from = faceFrom, let to = faceTo else { return nil }
        return AvatarFace.mix(from, to, progress(.face, time)).talking(voiceOpen(at: time), parts)
    }

    /// Head for another face, from wherever this one is now.
    func aimFace(at t: Double) {
        guard let parts = avatarArt?.parts, let name = avatarFaceName, name != faceName,
              let drawn = parts.faces[name] else { return }
        let new = AvatarFace(drawn)
        faceFrom = faceFrom.map { AvatarFace.mix($0, faceTo ?? new, progress(.face, t)) } ?? new
        faceTo = new
        faceName = name
        restart(.face, at: t)
    }

    func buildAvatar(in whole: CALayer, _ art: AvatarArt) {
        let parts = art.parts
        let figure = group(in: whole, about: Self.avatarMiddle)
        figure.position = Self.avatarAt
        figure.setAffineTransform(CGAffineTransform(scaleX: Self.avatarScale, y: Self.avatarScale))
        let face = { [unowned self] (t: Double) in avatarFace(at: t)! }
        let inputs: Inputs = [.spring, .talk]

        /// A group that nods and drops with the head.
        func head() -> CALayer {
            let layer = group(in: figure, about: CGPoint(x: parts.neck[0], y: parts.neck[1]))
            drive(layer, "transform") { t in
                let now = face(t)
                return CATransform3DRotate(CATransform3DMakeTranslation(0, now.dy, 0), now.tilt * .pi / 180, 0, 0, 1)
            }
            return layer
        }
        func still(_ names: [String], in parent: CALayer) {
            let shapes = names.flatMap { art.shapes($0) }
            guard !shapes.isEmpty else { return }
            image(in: parent, AvatarArt.box).contents = art.picture(shapes, fading: names.allSatisfy(parts.still.contains))
        }
        // The layers in parts.layers' order, as few pictures as the moving ones between them allow.
        var parent = head(), waiting: [String] = []
        func flush() {
            still(waiting, in: parent)
            waiting = []
        }
        for name in parts.layers {
            switch name {
            case "bust":                                        // the body stays as the head moves
                flush()
                still([name], in: figure)
                parent = head()
            case "live":
                flush()
                buildAvatarLive(in: parent, art, face: face, inputs)
            case "brows":
                flush()
                let brows = art.parts.option("brows", art.look.parts)
                let lift = art.parts.option("glasses", art.look.parts)?.browLift ?? 0
                for side in [\AvatarFace.browL, \AvatarFace.browR] {
                    let brow = shape(in: parent, width: brows?.w ?? 4.6)
                    brow.lineCap = .round
                    brow.strokeColor = art.colour(parts.brow.stroke)
                    drive(brow, "path") { t in
                        AvatarArt.line(face(t)[keyPath: side]) { (brows?.bend?[$0] ?? 0) - lift }
                    }
                }
            default:
                // Pictures do not mix fading and not: what stands still is flushed by itself.
                if let last = waiting.last, parts.still.contains(last) != parts.still.contains(name) { flush() }
                waiting.append(name)
            }
        }
        flush()
        for (name, shapes) in parts.extras.sorted(by: { $0.key < $1.key }) {
            let layer = image(in: parent, AvatarArt.box)
            layer.contents = art.picture(shapes)
            extraLayers[name] = layer
            drive(layer, "opacity") { face($0).extras[name] ?? 0 }
        }
    }

    private func buildAvatarLive(in parent: CALayer, _ art: AvatarArt, face: @escaping (Double) -> AvatarFace,
                                 _ inputs: Inputs) {
        let parts = art.parts
        let cheek = parts.cheeks.shape
        let cheekBox = CGRect(x: -14, y: -10, width: 28, height: 20)
        let cheekPicture = art.picture([cheek], cheekBox)
        for at in parts.cheeks.at {
            let layer = image(in: parent, cheekBox)
            layer.position = CGPoint(x: at[0], y: at[1])
            layer.contents = cheekPicture
            drive(layer, "opacity") { min(1, max(0, face($0).blush)) }
        }

        // The mouth: its dark inside, teeth and tongue cut to its shape, and its line.
        let style = parts.mouth
        let mouthGroup = group(in: parent)
        mouthGroup.position = CGPoint(x: 0, y: art.parts.option("beard", art.look.parts)?.mouthDy ?? 0)
        let path = { (t: Double) in AvatarArt.mouth(face(t).mouth) }
        let inside = shape(in: mouthGroup)
        inside.fillColor = art.colour(style.fill)
        drive(inside, "path", inputs, path)
        let clip = CALayer()
        clip.frame = CGRect(x: 0, y: 0, width: 200, height: 200)
        mouthGroup.addSublayer(clip)
        let mask = shape(in: clip)
        mask.fillColor = CGColor(gray: 0, alpha: 1)
        mask.removeFromSuperlayer()
        clip.mask = mask
        drive(mask, "path", inputs, path)
        let teeth = shape(in: clip, CGPath(rect: CGRect(x: -40, y: -30, width: 80, height: 30), transform: nil))
        teeth.fillColor = art.colour(style.teeth)
        let tongue = shape(in: clip, MascotArt.ellipse(0, 0, style.tongueSize[0], style.tongueSize[1]))
        tongue.fillColor = art.colour(style.tongue)
        let middle = { (now: AvatarFace) in (now.mouth[0] + now.mouth[6]) / 2 }
        drive(teeth, "position", inputs) { t in
            let now = face(t)
            return CGPoint(x: middle(now), y: now.teeth)
        }
        drive(tongue, "position", inputs) { t in
            let now = face(t)
            return CGPoint(x: middle(now), y: now.tongue)
        }
        let lips = shape(in: mouthGroup, width: style.w)
        lips.strokeColor = art.colour(style.stroke)
        lips.lineJoin = .round
        drive(lips, "path", inputs, path)
        avatarMouth = lips

        let eyeBox = CGRect(x: -16, y: -16, width: 32, height: 32)
        let iris = art.picture(parts.eye.iris, eyeBox), under = art.picture(parts.eye.under, eyeBox)
        let white = AvatarParts.path(parts.eye.white)
        for at in parts.eye.at {
            let eye = group(in: parent)
            eye.position = CGPoint(x: at[0], y: at[1])
            let blinking = group(in: eye)
            blinkers.append(blinking)
            let shut = image(in: blinking, eyeBox)
            shut.contents = under
            drive(shut, "opacity") { 1 - min(1, face($0).open * 4) }
            let ball = group(in: blinking)
            drive(ball, "transform") { t in
                let now = face(t)
                return CATransform3DMakeScale(now.size, max(0.04, now.size * now.open), 1)
            }
            drive(ball, "opacity") { min(1, max(0, face($0).open * 4 - 0.2)) }
            shape(in: ball, white).fillColor = art.colour("#fffdfb")
            let cut = CALayer()
            cut.bounds = eyeBox
            cut.position = .zero
            ball.addSublayer(cut)
            let round = shape(in: cut, white)
            round.fillColor = CGColor(gray: 0, alpha: 1)
            round.removeFromSuperlayer()
            cut.mask = round
            let pupil = image(in: cut, eyeBox)
            pupil.contents = iris
            drive(pupil, "position") { t in
                let now = face(t)
                return CGPoint(x: now.look[0], y: now.look[1])
            }
            drive(pupil, "transform.scale") { face($0).pupil }
            let lid = shape(in: blinking)
            lid.strokeColor = art.colour(parts.lid.stroke)
            lid.lineCap = .round
            drive(lid, "path") { AvatarArt.line(face($0).lid) }
            drive(lid, "lineWidth") { face($0).lidW }
            avatarLids.append(lid)
        }
    }
}
