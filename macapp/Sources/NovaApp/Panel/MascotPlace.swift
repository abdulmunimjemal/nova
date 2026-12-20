import Foundation

/// Where the mascot stands, in the file the old overlay reads and writes too (overlay.json in the data folder), so
/// switching between the two keeps the place. `relX` and `relTop` count from the top left corner of its screen.
nonisolated struct MascotPlace: Codable, Equatable {
    var x: Int
    var y: Int
    var screenId: Int?
    var screenName: String
    var relX: Double
    var relTop: Double

    static let size = CGSize(width: 220, height: 140)

    enum CodingKeys: String, CodingKey {
        case x, y, screenId = "screen_id", screenName = "screen_name", relX = "rel_x", relTop = "rel_top"
    }

    /// The parts of a display that matter here, in AppKit coordinates.
    struct Screen: Equatable {
        var id: Int
        var name: String
        var frame: CGRect
        /// Without the menu bar and the Dock.
        var visible: CGRect
        /// The height of the notch.
        var notch = 0.0
    }

    static func load(_ url: URL) -> MascotPlace? {
        (try? Data(contentsOf: url)).flatMap { try? JSONDecoder().decode(MascotPlace.self, from: $0) }
    }

    func save(_ url: URL) {
        let encoder = JSONEncoder()
        encoder.outputFormatting = .prettyPrinted
        try? encoder.encode(self).write(to: url, options: .atomic)
    }

    /// The window's frame for a saved place: on its own screen, or at the top of the first one when that is gone.
    /// The first of `screens` has the menu bar.
    static func frame(_ saved: MascotPlace?, on screens: [Screen]) -> CGRect {
        guard let first = screens.first else { return CGRect(origin: .zero, size: size) }
        guard let saved, let screen = screens.first(where: { $0.id == saved.screenId })
                ?? screens.first(where: { !saved.screenName.isEmpty && $0.name == saved.screenName })
        else { return top(of: first) }
        return clamp(CGPoint(x: screen.frame.minX + saved.relX, y: screen.frame.maxY - saved.relTop - size.height), to: screen)
    }

    /// Centred, just under the menu bar or the notch.
    static func top(of screen: Screen) -> CGRect {
        let top = min(screen.visible.maxY, screen.frame.maxY - screen.notch)
        return CGRect(x: (screen.frame.midX - size.width / 2).rounded(), y: (top - size.height).rounded(),
                      width: size.width, height: size.height)
    }

    /// Wholly on the screen, rounded to whole points.
    static func clamp(_ origin: CGPoint, to screen: Screen) -> CGRect {
        let area = screen.visible
        return CGRect(x: min(max(origin.x, area.minX), area.maxX - size.width).rounded(),
                      y: min(max(origin.y, area.minY), area.maxY - size.height).rounded(),
                      width: size.width, height: size.height)
    }

    /// The screen that holds most of the window, else the nearest one.
    static func screen(for frame: CGRect, of screens: [Screen]) -> Screen? {
        func share(_ screen: Screen) -> Double {
            let part = screen.frame.intersection(frame)
            return part.isNull ? 0 : part.width * part.height
        }
        func distance(_ screen: Screen) -> Double {
            hypot(max(screen.frame.minX - frame.midX, 0, frame.midX - screen.frame.maxX),
                  max(screen.frame.minY - frame.midY, 0, frame.midY - screen.frame.maxY))
        }
        let best = screens.max { share($0) < share($1) }
        return best.map(share) ?? 0 > 0 ? best : screens.min { distance($0) < distance($1) }
    }

    /// The place of a window that was dropped. `primaryHeight` is the height of the screen with the menu bar.
    init(frame: CGRect, on screen: Screen, primaryHeight: Double) {
        x = Int(frame.minX)
        y = Int(primaryHeight - frame.maxY)
        (screenId, screenName) = (screen.id, screen.name)
        relX = frame.minX - screen.frame.minX
        relTop = screen.frame.maxY - frame.maxY
    }
}
