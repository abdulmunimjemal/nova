import SwiftUI

/// Draws SVG path data, so icons and the mascot are the very shapes of the old window. `box` is the drawing's
/// viewBox; it is stretched over the view.
nonisolated struct Drawn: Shape {
    let source: Path
    let box: CGFloat

    init(_ data: String, box: CGFloat) { (source, self.box) = (SVG.path(data), box) }

    func path(in rect: CGRect) -> Path {
        source.applying(CGAffineTransform(translationX: rect.minX, y: rect.minY)
            .scaledBy(x: rect.width / box, y: rect.height / box))
    }
}

/// Reads the path commands Nova's drawings use: M L H V C S Q A Z, absolute and relative.
nonisolated enum SVG {
    static func path(_ data: String) -> Path {
        var path = Path(), words = Words(data)
        var at = CGPoint.zero, start = CGPoint.zero, control = CGPoint.zero
        var command: Character = "M"
        func place(_ x: Double, _ y: Double) -> CGPoint {
            command.isLowercase ? CGPoint(x: at.x + x, y: at.y + y) : CGPoint(x: x, y: y)
        }
        while let next = words.command(after: command) {
            command = next
            var bend: CGPoint?
            switch Character(command.lowercased()) {
            case "m":
                at = place(words.number(), words.number())
                start = at
                path.move(to: at)
            case "l":
                at = place(words.number(), words.number())
                path.addLine(to: at)
            case "h":
                let x = words.number()
                at.x = command == "h" ? at.x + x : x
                path.addLine(to: at)
            case "v":
                let y = words.number()
                at.y = command == "v" ? at.y + y : y
                path.addLine(to: at)
            case "c", "s":
                let first = command.lowercased() == "c" ? place(words.number(), words.number())
                    : CGPoint(x: 2 * at.x - control.x, y: 2 * at.y - control.y)
                let second = place(words.number(), words.number()), end = place(words.number(), words.number())
                path.addCurve(to: end, control1: first, control2: second)
                (at, bend) = (end, second)
            case "q":
                let middle = place(words.number(), words.number()), end = place(words.number(), words.number())
                path.addQuadCurve(to: end, control: middle)
                at = end
            case "a":
                let radius = words.number()
                _ = (words.number(), words.number())        // circles only: the same radius twice, no tilt
                let isLarge = words.flag(), isClockwise = words.flag()
                let end = place(words.number(), words.number())
                addArc(to: end, from: at, radius: radius, isLarge: isLarge, isClockwise: isClockwise, &path)
                at = end
            default:
                path.closeSubpath()
                at = start
            }
            control = bend ?? at
        }
        return path
    }

    private static func addArc(to end: CGPoint, from start: CGPoint, radius: Double, isLarge: Bool, isClockwise: Bool,
                               _ path: inout Path) {
        let dx = end.x - start.x, dy = end.y - start.y, span = hypot(dx, dy)
        guard span > 0 else { return }
        let r = max(radius, span / 2), rise = (r * r - span * span / 4).squareRoot()
        let side: Double = isLarge == isClockwise ? 1 : -1
        let middle = CGPoint(x: (start.x + end.x) / 2 + side * rise * dy / span,
                             y: (start.y + end.y) / 2 - side * rise * dx / span)
        // SwiftUI names the direction as seen with the y axis pointing up.
        path.addArc(center: middle, radius: r, startAngle: .radians(atan2(start.y - middle.y, start.x - middle.x)),
                    endAngle: .radians(atan2(end.y - middle.y, end.x - middle.x)), clockwise: !isClockwise)
    }

    private struct Words {
        private let text: [Character]
        private var index = 0
        init(_ data: String) { text = Array(data) }

        private mutating func skip() {
            while index < text.count, text[index].isWhitespace || text[index] == "," { index += 1 }
        }

        /// The next command letter; without one the last repeats, as the format has it.
        mutating func command(after last: Character) -> Character? {
            skip()
            guard index < text.count else { return nil }
            if text[index].isLetter { defer { index += 1 }; return text[index] }
            return last == "M" ? "L" : last == "m" ? "l" : last
        }

        /// Numbers may run together: "4.6-.5.9".
        mutating func number() -> Double {
            skip()
            let start = index
            var hasPoint = false
            while index < text.count {
                let c = text[index]
                if c == ".", !hasPoint { hasPoint = true } else if !(c.isNumber || (c == "-" && index == start)) { break }
                index += 1
            }
            return Double(String(text[start..<index])) ?? 0
        }

        mutating func flag() -> Bool {
            skip()
            defer { index += 1 }
            return index < text.count && text[index] == "1"
        }
    }
}
