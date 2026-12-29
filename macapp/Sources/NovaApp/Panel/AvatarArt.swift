import AppKit

/// The avatar's parts drawn into pictures. What does not move is drawn once, so nothing of it costs anything after.
struct AvatarArt {
    let parts: AvatarParts
    let look: AvatarLook

    /// Room for everything around the 200 point drawing: hats, hearts, the question mark.
    static let box = CGRect(x: -12, y: -12, width: 224, height: 224)
    static let scale = 2.0

    /// A colour written as #rrggbb or #rrggbbaa, or a role of the look. Clear when neither.
    func colour(_ value: String?, _ alpha: Double = 1) -> CGColor {
        let text = value.flatMap { $0.hasPrefix("#") ? $0 : look.colours[$0] } ?? "#00000000"
        let digits = String(text.dropFirst())
        guard let n = Int(digits, radix: 16), digits.count == 6 || digits.count == 8 else { return RGB(0).cg(0) }
        return digits.count == 6 ? RGB(n).cg(alpha) : RGB(n >> 8).cg(alpha * Double(n & 255) / 255)
    }

    /// Every layer's shapes, in the order they are drawn: what every avatar has, then what the picks add.
    func shapes(_ layer: String) -> [AvatarParts.Shape] {
        let chosen = parts.slots.compactMap { parts.option($0.id, look.parts) }
        if chosen.contains(where: { $0.hides.contains(layer) }) { return [] }
        return (parts.base[layer] ?? []) + chosen.flatMap { $0.layers[layer] ?? [] }
    }

    func draw(_ shape: AvatarParts.Shape, in c: CGContext) {
        guard let path = AvatarParts.path(shape.d) else { return }
        c.saveGState()
        defer { c.restoreGState() }
        c.setAlpha(shape.op ?? 1)
        c.beginTransparencyLayer(auxiliaryInfo: nil)
        defer { c.endTransparencyLayer() }
        let rule: CGPathFillRule = shape.evenodd == true ? .evenOdd : .winding
        if let fill = shape.fill {
            c.saveGState()
            c.addPath(path)
            if let gradient = parts.gradients[fill] {
                c.clip(using: rule)
                paint(gradient, over: path.boundingBoxOfPath, in: c)
            } else {
                c.setFillColor(colour(fill))
                c.fillPath(using: rule)
            }
            c.restoreGState()
        }
        if let stroke = shape.stroke {
            c.addPath(path)
            c.setStrokeColor(colour(stroke))
            c.setLineWidth(shape.w ?? 1)
            c.setLineCap(.round)
            c.setLineJoin(.round)
            c.strokePath()
        }
    }

    /// A gradient in the units of the shape's box, as SVG has it.
    private func paint(_ gradient: AvatarParts.Gradient, over box: CGRect, in c: CGContext) {
        let colours = gradient.stops.map { colour($0.colour, $0.alpha) } as CFArray
        guard box.width > 0, box.height > 0,
              let made = CGGradient(colorsSpace: CGColorSpace(name: CGColorSpace.sRGB), colors: colours,
                                    locations: gradient.stops.map { CGFloat($0.at) }) else { return }
        c.translateBy(x: box.minX, y: box.minY)
        c.scaleBy(x: box.width, y: box.height)
        let both: CGGradientDrawingOptions = [.drawsBeforeStartLocation, .drawsAfterEndLocation]
        if gradient.type == "radial", let at = gradient.at, let r = gradient.r {
            let centre = CGPoint(x: at[0], y: at[1])
            c.drawRadialGradient(made, startCenter: centre, startRadius: 0, endCenter: centre, endRadius: r, options: both)
        } else if let from = gradient.from, let to = gradient.to {
            c.drawLinearGradient(made, start: CGPoint(x: from[0], y: from[1]), end: CGPoint(x: to[0], y: to[1]), options: both)
        }
    }

    /// Shapes as one picture of `rect`; `fading` lets it run out at the foot of the bust.
    func picture(_ shapes: [AvatarParts.Shape], _ rect: CGRect = AvatarArt.box, fading: Bool = false) -> CGImage? {
        guard !shapes.isEmpty else { return nil }
        return MascotArt.picture(rect, scale: Self.scale) { c in
            for shape in shapes { draw(shape, in: c) }
            guard fading, parts.fade.count == 2,
                  let ramp = CGGradient(colorsSpace: CGColorSpace(name: CGColorSpace.sRGB),
                                        colors: [RGB(0).cg(1), RGB(0).cg(0)] as CFArray, locations: [0, 1]) else { return }
            c.setBlendMode(.destinationIn)
            c.drawLinearGradient(ramp, start: CGPoint(x: 0, y: parts.fade[0]), end: CGPoint(x: 0, y: parts.fade[1]),
                                 options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])
        }
    }

    // MARK: The moving lines

    static func line(_ p: [Double], dy: (Int) -> Double = { _ in 0 }) -> CGPath {
        let path = CGMutablePath()
        guard p.count >= 8 else { return path }
        func at(_ i: Int) -> CGPoint { CGPoint(x: p[i], y: p[i + 1] + dy(i / 2)) }
        path.move(to: at(0))
        path.addCurve(to: at(6), control1: at(2), control2: at(4))
        return path
    }

    static func mouth(_ p: [Double]) -> CGPath {
        let path = CGMutablePath()
        guard p.count == 14 else { return path }
        let at = { (i: Int) in CGPoint(x: p[i], y: p[i + 1]) }
        path.move(to: at(0))
        path.addCurve(to: at(6), control1: at(2), control2: at(4))
        path.addCurve(to: at(12), control1: at(8), control2: at(10))
        path.closeSubpath()
        return path
    }
}
