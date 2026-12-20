import Foundation

/// How the app was started.
struct Options {
    /// Started by the engine: states and levels arrive on standard input.
    var isPiped = false
    /// Nova's own pictures of the screen may include its panel (the setting capture.own_windows).
    var isCapturable = false
    var opens = false
    var page: Page?
    /// With --section: the item to open there, such as a settings group.
    var detail: String?
    var size: CGSize?
    var isDark: Bool?
    /// Development: open windows behind the others, without activating, and print their ids.
    var isShot = false
    /// Development: one window with the floating mascot in every state.
    var isGallery = false
    /// Development, with --gallery: the meeting windows; the word names the picture.
    var meetingScene: String?
    /// Development: with --shot, the windows of the meeting the server plays.
    var showsMeeting = false
    /// Development, with --gallery: the menu bar box instead.
    var showsCards = false

    init(_ arguments: [String]) {
        var rest = arguments.dropFirst()
        while let word = rest.popFirst() {
            switch word {
            case "--pipe": isPiped = true
            case "--debug-capturable", "--capturable": isCapturable = true
            case "--open": opens = true
            case "--section": page = rest.popFirst().flatMap(Page.init)
            case "--detail": detail = rest.popFirst()
            case "--size":
                let parts = (rest.popFirst() ?? "").split(separator: "x").compactMap { Double($0) }
                if parts.count == 2 { size = CGSize(width: parts[0], height: parts[1]) }
            case "--appearance": isDark = rest.popFirst() == "dark"
            case "--shot": isShot = true
            case "--gallery": isGallery = true
            case "--cards": showsCards = true
            case "--scene": meetingScene = rest.popFirst()
            case "--meeting": showsMeeting = true
            default: break
            }
        }
    }
}
