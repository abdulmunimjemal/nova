import AppKit

/// Where the meeting window sits on one display: a corner and the distance to it, so it grows away from the edge it
/// was put at, and returns there. Each display has its own.
nonisolated struct MeetingPlace: Codable, Equatable {
    var atRight = true
    var atBottom = false
    /// From the glass to the sides of the usable screen.
    var x = 12.0
    var y = 12.0
    var width = 400.0
    /// How tall the panel may grow; nil until the user drags the edge: 70% of the screen.
    var height: Double?
    var isOpen = true
    /// The user dragged it here. Until then it opens beside the mascot.
    var isChosen: Bool?

    static let widths = 320.0...640.0
    static let snap = 28.0
    static let edge = 12.0

    /// The glass may grow to this, whatever was saved, on this screen.
    func tallest(visible: CGRect) -> Double {
        min(max(220, height ?? visible.height * 0.7), visible.height - 2 * Self.edge)
    }

    func widest(visible: CGRect) -> Double { min(max(Self.widths.lowerBound, width), Self.widths.upperBound, visible.width - 24) }

    /// The window's frame. The window is as large as the glass may become, plus a margin, with the glass in the
    /// corner this place names.
    func frame(margin: Double, visible: CGRect) -> CGRect {
        let size = CGSize(width: Self.widths.upperBound + 2 * margin, height: visible.height - 2 * Self.edge + 2 * margin)
        let x = min(max(0, x), visible.width - 60), y = min(max(0, y), visible.height - 40)
        return CGRect(x: atRight ? visible.maxX - x + margin - size.width : visible.minX + x - margin,
                      y: atBottom ? visible.minY + y - margin : visible.maxY - y + margin - size.height,
                      width: size.width, height: size.height)
    }

    /// Beside the mascot, level with it: at its right, or at its left when there is no room. Where neither side has
    /// room, or the user chose a place, it stays as it is.
    func beside(_ mascot: CGRect, visible: CGRect) -> MeetingPlace {
        guard isChosen != true, visible.intersects(mascot) else { return self }
        let wide = widest(visible: visible) + Self.edge
        var next = self
        if mascot.maxX + Self.edge + wide <= visible.maxX {
            (next.atRight, next.x) = (false, mascot.maxX + Self.edge - visible.minX)
        } else if mascot.minX - Self.edge - wide >= visible.minX {
            (next.atRight, next.x) = (true, visible.maxX - mascot.minX + Self.edge)
        } else {
            return self
        }
        next.atBottom = mascot.midY < visible.midY
        let level = next.atBottom ? mascot.minY - visible.minY : visible.maxY - mascot.maxY
        next.y = max(Self.edge, min(level, visible.height - tallest(visible: visible) - Self.edge))
        return next
    }

    /// Where the offer opens: under the mascot, or over it in the lower half of the screen; at the top without one.
    static func offer(size: CGSize, mascot: CGRect?, visible: CGRect) -> CGRect {
        let mark = mascot ?? CGRect(x: visible.midX, y: visible.maxY, width: 0, height: 0)
        let x = min(max(visible.minX, mark.midX - size.width / 2), visible.maxX - size.width)
        let y = mark.midY < visible.midY ? max(visible.minY, mark.maxY) : min(visible.maxY, mark.minY) - size.height
        return CGRect(origin: CGPoint(x: x, y: y), size: size)
    }

    /// Dropped here. The nearest corner holds it from now on; close to an edge it snaps to it.
    func dropped(glass: CGRect, visible: CGRect) -> MeetingPlace {
        var next = self
        next.atRight = glass.midX > visible.midX
        next.atBottom = glass.midY < visible.midY
        next.isChosen = true
        func settle(_ gap: Double) -> Double { gap < Self.snap ? Self.edge : gap.rounded() }
        next.x = settle(next.atRight ? visible.maxX - glass.maxX : glass.minX - visible.minX)
        next.y = settle(next.atBottom ? glass.minY - visible.minY : visible.maxY - glass.maxY)
        return next
    }
}

/// All displays, and the one used last.
nonisolated struct MeetingPlaces: Codable, Equatable {
    var screens: [String: MeetingPlace] = [:]
    var textScale: Double?
    var last: String?

    static func load(_ url: URL) -> MeetingPlaces {
        (try? Data(contentsOf: url)).flatMap { try? JSONDecoder().decode(MeetingPlaces.self, from: $0) } ?? MeetingPlaces()
    }

    func save(_ url: URL) { try? JSONEncoder().encode(self).write(to: url, options: .atomic) }
}
