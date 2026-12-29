import Accelerate
import AppKit

/// The shapes, colours and pictures of the mascot, as novakit/ui/overlay/nova.html draws them. All coordinates are
/// that page's: from the top left, with the body centred at (70, 70).
nonisolated struct RGB: Equatable {
    var r, g, b: Double

    init(_ hex: Int) { (r, g, b) = (Double(hex >> 16 & 255) / 255, Double(hex >> 8 & 255) / 255, Double(hex & 255) / 255) }
    init(_ r: Double, _ g: Double, _ b: Double) { (self.r, self.g, self.b) = (r, g, b) }

    func mix(_ other: RGB, _ t: Double) -> RGB {
        RGB(r + (other.r - r) * t, g + (other.g - g) * t, b + (other.b - b) * t)
    }

    /// Hue in degrees, saturation and lightness.
    var hsl: (h: Double, s: Double, l: Double) {
        let high = max(r, g, b), low = min(r, g, b), spread = high - low, l = (high + low) / 2
        guard spread > 0 else { return (0, 0, l) }
        let h = high == r ? (g - b) / spread : high == g ? (b - r) / spread + 2 : (r - g) / spread + 4
        return ((h * 60 + 360).truncatingRemainder(dividingBy: 360), spread / (1 - abs(2 * l - 1)), l)
    }

    init(hue: Double, saturation: Double, lightness: Double) {
        let a = saturation * min(lightness, 1 - lightness)
        func part(_ n: Double) -> Double {
            let k = (n + hue / 30).truncatingRemainder(dividingBy: 12)
            return lightness - a * max(-1, min(k - 3, 9 - k, 1))
        }
        self.init(part(0), part(8), part(4))
    }

    /// What the page's alarm filter does to a colour: hue-rotate(115deg), then saturate(1.7).
    var alarmed: RGB {
        func clamp(_ v: Double) -> Double { min(max(v, 0), 1) }
        let angle = 115.0 * .pi / 180, co = cos(angle), si = sin(angle)
        let h = RGB(clamp((0.213 + co * 0.787 - si * 0.213) * r + (0.715 - co * 0.715 - si * 0.715) * g + (0.072 - co * 0.072 + si * 0.928) * b),
                    clamp((0.213 - co * 0.213 + si * 0.143) * r + (0.715 + co * 0.285 + si * 0.140) * g + (0.072 - co * 0.072 - si * 0.283) * b),
                    clamp((0.213 - co * 0.213 - si * 0.787) * r + (0.715 - co * 0.715 + si * 0.715) * g + (0.072 + co * 0.928 + si * 0.072) * b))
        let s = 1.7
        return RGB(clamp((0.213 + 0.787 * s) * h.r + (0.715 - 0.715 * s) * h.g + (0.072 - 0.072 * s) * h.b),
                   clamp((0.213 - 0.213 * s) * h.r + (0.715 + 0.285 * s) * h.g + (0.072 - 0.072 * s) * h.b),
                   clamp((0.213 - 0.213 * s) * h.r + (0.715 - 0.715 * s) * h.g + (0.072 + 0.928 * s) * h.b))
    }

    func cg(_ alpha: Double = 1) -> CGColor { CGColor(srgbRed: r, green: g, blue: b, alpha: alpha) }
}

/// The mouth: corners at (cx -+ half, cy). A smile pulls the middle down, open drops the lower lip, and purse turns
/// it into a small rounded "o". Both forms are two curves, so Core Animation can move from one to the other.
nonisolated struct Mouth: Equatable {
    var left, right: CGPoint
    /// The control points of the upper curve, left to right, and of the lower one, right to left.
    var upper1, upper2, lower1, lower2: CGPoint

    init(cx: Double, cy: Double, half: Double, smile: Double, open: Double, purse: Double) {
        let s = smile * 3.2
        let top = cy + s * 0.9, bottom = top + 0.6 + open * 15
        if purse > 0.02 {
            let rx = half + (2.4 - half) * purse, ry = 0.6 + 1.8 * purse + open * 3
            let y = cy + s * 0.5 * (1 - purse) + 0.5
            (left, right) = (CGPoint(x: cx - rx, y: y), CGPoint(x: cx + rx, y: y))
            (upper1, upper2) = (CGPoint(x: cx - rx, y: y - ry * 1.3), CGPoint(x: cx + rx, y: y - ry * 1.3))
            (lower1, lower2) = (CGPoint(x: cx + rx, y: y + ry * 1.3), CGPoint(x: cx - rx, y: y + ry * 1.3))
        } else {
            (left, right) = (CGPoint(x: cx - half, y: cy), CGPoint(x: cx + half, y: cy))
            // The page draws these as quadratic curves; here as the same curves in cubic form.
            func cubic(_ from: CGPoint, _ q: Double, _ to: CGPoint) -> (CGPoint, CGPoint) {
                (CGPoint(x: from.x + (cx - from.x) * 2 / 3, y: from.y + (q - from.y) * 2 / 3),
                 CGPoint(x: to.x + (cx - to.x) * 2 / 3, y: to.y + (q - to.y) * 2 / 3))
            }
            (upper1, upper2) = cubic(left, top * 2 - cy, right)
            (lower1, lower2) = cubic(right, bottom * 2 - cy, left)
        }
    }

    var path: CGPath {
        let p = CGMutablePath()
        p.move(to: left)
        p.addCurve(to: right, control1: upper1, control2: upper2)
        p.addCurve(to: left, control1: lower1, control2: lower2)
        p.closeSubpath()
        return p
    }

    /// The wobbly worried mouth of a problem.
    static func worried(cx: Double, cy: Double, w: Double, s: Double, wob: Double, open: Double) -> CGPath {
        let p = CGMutablePath()
        let a = CGPoint(x: cx - w, y: cy + 1)
        let b = CGPoint(x: a.x + w, y: a.y - 1 + s * 0.4)
        let c = CGPoint(x: b.x + w, y: b.y + 1 - s * 0.4)
        p.move(to: a)
        p.addQuadCurve(to: b, control: CGPoint(x: a.x + w * 0.5, y: a.y - 2.4 - wob + s * 0.3))
        p.addQuadCurve(to: c, control: CGPoint(x: b.x + w * 0.5, y: b.y + 1.4 + wob + s * 0.3))
        p.addQuadCurve(to: a, control: CGPoint(x: cx, y: cy + 1 + open * 12))
        p.closeSubpath()
        return p
    }
}

/// The paths of the page, and its pictures.
enum MascotArt {
    static func path(_ build: (CGMutablePath) -> Void) -> CGPath {
        let p = CGMutablePath()
        build(p)
        return p
    }

    static func ellipse(_ cx: Double, _ cy: Double, _ rx: Double, _ ry: Double, turned degrees: Double = 0) -> CGPath {
        var turn = CGAffineTransform(translationX: cx, y: cy).rotated(by: degrees * .pi / 180).translatedBy(x: -cx, y: -cy)
        return CGPath(ellipseIn: CGRect(x: cx - rx, y: cy - ry, width: rx * 2, height: ry * 2), transform: &turn)
    }

    static func curve(_ from: (Double, Double), _ control: (Double, Double), _ to: (Double, Double)) -> CGPath {
        path {
            $0.move(to: CGPoint(x: from.0, y: from.1))
            $0.addQuadCurve(to: CGPoint(x: to.0, y: to.1), control: CGPoint(x: control.0, y: control.1))
        }
    }

    /// A move followed by cubic curves, six numbers each.
    static func shape(_ start: (Double, Double), _ curves: [[Double]], closed: Bool = true) -> CGPath {
        path {
            $0.move(to: CGPoint(x: start.0, y: start.1))
            for c in curves {
                $0.addCurve(to: CGPoint(x: c[4], y: c[5]), control1: CGPoint(x: c[0], y: c[1]),
                            control2: CGPoint(x: c[2], y: c[3]))
            }
            if closed { $0.closeSubpath() }
        }
    }

    static let body = shape((70, 36), [[95, 36, 106, 55, 106, 74], [106, 94, 91, 104, 70, 104],
                                       [49, 104, 34, 94, 34, 74], [34, 55, 45, 36, 70, 36]])
    static let bodyBox = CGRect(x: 34, y: 36, width: 72, height: 68)
    static let star = shape((0, -5.6), [[0.9, -1.6, 1.6, -0.9, 5.6, 0], [1.6, 0.9, 0.9, 1.6, 0, 5.6],
                                        [-0.9, 1.6, -1.6, 0.9, -5.6, 0], [-1.6, -0.9, -0.9, -1.6, 0, -5.6]])
    /// The other things the antenna can carry.
    static let tipHeart = shape((0, 5), [[-3, 2.8, -5.6, 0.6, -5.6, -1.8], [-5.6, -5.4, -1.2, -5.8, 0, -2.8],
                                         [1.2, -5.8, 5.6, -5.4, 5.6, -1.8], [5.6, 0.6, 3, 2.8, 0, 5]])
    static let tipDot = ellipse(0, 0, 4, 4)
    static let spark = shape((0, -3), [[0.5, -0.8, 0.8, -0.5, 3, 0], [0.8, 0.5, 0.5, 0.8, 0, 3],
                                       [-0.5, 0.8, -0.8, 0.5, -3, 0], [-0.8, -0.5, -0.5, -0.8, 0, -3]])
    static let heart = shape((0, 4.6), [[-3, 2.4, -5.4, 0.2, -5.4, -2], [-5.4, -5.4, -1.2, -5.8, 0, -2.8],
                                        [1.2, -5.8, 5.4, -5.4, 5.4, -2], [5.4, 0.2, 3, 2.4, 0, 4.6]])
    static let sweat = shape((101, 52), [[101, 52, 97.5, 57, 97.5, 59.2], [97.5, 61.2, 99.1, 62.6, 101, 62.6],
                                         [102.9, 62.6, 104.5, 61.2, 104.5, 59.2], [104.5, 57, 101, 52, 101, 52]])
    static let cursor = path {
        $0.addLines(between: [(0, 0), (0, 13), (3.3, 9.9), (5.6, 15), (7.6, 14.1), (5.4, 9.1), (9.8, 9.1)].map {
            CGPoint(x: $0.0, y: $0.1)
        })
        $0.closeSubpath()
    }
    static let tongueOut = path {
        $0.move(to: CGPoint(x: 72.6, y: 88.2))
        $0.addQuadCurve(to: CGPoint(x: 78.2, y: 88.8), control: CGPoint(x: 75.2, y: 93.2))
    }

    /// The "z" at size 13, its baseline at the origin.
    static let letterZ: CGPath = {
        let font = NSFont.systemFont(ofSize: 13, weight: .bold) as CTFont
        var character: UniChar = 122, glyph: CGGlyph = 0
        CTFontGetGlyphsForCharacters(font, &character, &glyph, 1)
        var flip = CGAffineTransform(scaleX: 1, y: -1)
        return CTFontCreatePathForGlyph(font, glyph, &flip) ?? CGMutablePath()
    }()

    // MARK: Pictures

    private static let space = CGColorSpace(name: CGColorSpace.sRGB)!

    /// A picture of `rect`, drawn in the page's coordinates.
    static func picture(_ rect: CGRect, scale: Double = 4, _ draw: (CGContext) -> Void) -> CGImage? {
        let width = Int((rect.width * scale).rounded(.up)), height = Int((rect.height * scale).rounded(.up))
        guard width > 0, height > 0,
              let c = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
                                space: space, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
        c.translateBy(x: 0, y: Double(height))
        c.scaleBy(x: scale, y: -scale)
        c.translateBy(x: -rect.minX, y: -rect.minY)
        draw(c)
        return c.makeImage()
    }

    /// A shape of one colour with a Gaussian blur, made once so nothing is ever blurred while it moves.
    static func blurred(_ rect: CGRect, color: RGB, sigma: Double, scale: Double = 2,
                        _ draw: (CGContext) -> Void) -> CGImage? {
        guard let sharp = picture(rect, scale: scale, { c in
            c.setFillColor(gray: 1, alpha: 1)
            c.setStrokeColor(gray: 1, alpha: 1)
            draw(c)
        }), let data = sharp.dataProvider?.data, let bytes = CFDataGetBytePtr(data) else { return nil }
        let width = sharp.width, height = sharp.height, row = sharp.bytesPerRow
        let s = sigma * scale, reach = Int((s * 3).rounded(.up))
        var kernel = (-reach...reach).map { Float(exp(-Double($0 * $0) / (2 * s * s))) }
        let sum = kernel.reduce(0, +)
        kernel = kernel.map { $0 / sum }
        // Across, then down, on the alpha alone.
        func pass(_ source: [Float], length: Int, count: Int, stride: Int, skip: Int) -> [Float] {
            var out = [Float](repeating: 0, count: source.count)
            var line = [Float](repeating: 0, count: length + reach * 2), result = [Float](repeating: 0, count: length)
            for n in 0..<count {
                for i in 0..<length { line[i + reach] = source[n * skip + i * stride] }
                vDSP_conv(line, 1, kernel, 1, &result, 1, vDSP_Length(length), vDSP_Length(kernel.count))
                for i in 0..<length { out[n * skip + i * stride] = result[i] }
            }
            return out
        }
        var alpha = [Float](repeating: 0, count: width * height)
        for y in 0..<height { for x in 0..<width { alpha[y * width + x] = Float(bytes[y * row + x * 4 + 3]) / 255 } }
        alpha = pass(alpha, length: width, count: height, stride: 1, skip: width)
        alpha = pass(alpha, length: height, count: width, stride: width, skip: 1)
        var pixels = [UInt8](repeating: 0, count: width * height * 4)
        for i in 0..<(width * height) {
            let a = Double(min(max(alpha[i], 0), 1))
            pixels[i * 4] = UInt8(color.r * a * 255 + 0.5)
            pixels[i * 4 + 1] = UInt8(color.g * a * 255 + 0.5)
            pixels[i * 4 + 2] = UInt8(color.b * a * 255 + 0.5)
            pixels[i * 4 + 3] = UInt8(a * 255 + 0.5)
        }
        return pixels.withUnsafeMutableBytes {
            CGContext(data: $0.baseAddress, width: width, height: height, bitsPerComponent: 8, bytesPerRow: width * 4,
                      space: space, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)?.makeImage()
        }
    }

    static func gradient(_ stops: [(Double, RGB, Double)]) -> CGGradient {
        CGGradient(colorsSpace: space, colors: stops.map { $0.1.cg($0.2) } as CFArray, locations: stops.map { CGFloat($0.0) })!
    }

    /// SVG's radial gradient in the units of a shape's box.
    static func radial(_ c: CGContext, in shape: CGPath, box: CGRect, at center: CGPoint, radius: Double,
                       _ gradient: CGGradient) {
        c.saveGState()
        c.addPath(shape)
        c.clip()
        c.translateBy(x: box.minX, y: box.minY)
        c.scaleBy(x: box.width, y: box.height)
        c.drawRadialGradient(gradient, startCenter: center, startRadius: 0, endCenter: center, endRadius: radius,
                             options: .drawsAfterEndLocation)
        c.restoreGState()
    }

    static func linear(_ c: CGContext, in shape: CGPath, from: CGPoint, to: CGPoint, _ gradient: CGGradient) {
        c.saveGState()
        c.addPath(shape)
        c.clip()
        c.drawLinearGradient(gradient, start: from, end: to, options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])
        c.restoreGState()
    }

    /// The caption pill with its text and shadow, and how large it is without the shadow.
    static func caption(_ text: String, scale: Double) -> (image: CGImage?, size: CGSize) {
        let font = NSFont.systemFont(ofSize: 11.5, weight: .semibold)
        let attributes: [NSAttributedString.Key: Any] = [
            .font: font, .kern: 0.1, .foregroundColor: NSColor(srgbRed: 246 / 255, green: 243 / 255, blue: 1, alpha: 1),
        ]
        var line = CTLineCreateWithAttributedString(NSAttributedString(string: text, attributes: attributes))
        let room = 206.0 - 24
        var width = CTLineGetTypographicBounds(line, nil, nil, nil)
        if width > room {
            let dots = CTLineCreateWithAttributedString(NSAttributedString(string: "\u{2026}", attributes: attributes))
            line = CTLineCreateTruncatedLine(line, room, .end, dots) ?? line
            width = CTLineGetTypographicBounds(line, nil, nil, nil)
        }
        let size = CGSize(width: (min(width, room) + 24).rounded(.up), height: 25.4)
        let image = picture(CGRect(origin: .zero, size: size).insetBy(dx: -14, dy: -14), scale: scale) { c in
            let pill = CGRect(origin: .zero, size: size)
            let round = CGPath(roundedRect: pill, cornerWidth: size.height / 2, cornerHeight: size.height / 2, transform: nil)
            c.saveGState()
            // A shadow's offset and blur count in pixels, from the bottom.
            c.setShadow(offset: CGSize(width: 0, height: -2 * scale), blur: 10 * scale,
                        color: RGB(20 / 255, 10 / 255, 60 / 255).cg(0.25))
            c.setFillColor(RGB(26 / 255, 21 / 255, 56 / 255).cg(0.80))
            c.addPath(round)
            c.fillPath()
            c.restoreGState()
            let inner = pill.insetBy(dx: 0.5, dy: 0.5)
            c.addPath(CGPath(roundedRect: inner, cornerWidth: inner.height / 2, cornerHeight: inner.height / 2, transform: nil))
            c.setStrokeColor(gray: 1, alpha: 0.16)
            c.setLineWidth(1)
            c.strokePath()
            c.textMatrix = CGAffineTransform(scaleX: 1, y: -1)
            c.textPosition = CGPoint(x: 12, y: 5 + (14.4 + font.ascender + font.descender) / 2)
            CTLineDraw(line, c)
        }
        return (image, size)
    }
}
