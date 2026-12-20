import AppKit

@main
enum Main {
    static func main() {
        let options = Options(CommandLine.arguments)
        useSlimScrollBars()
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        if let isDark = options.isDark { app.appearance = NSAppearance(named: isDark ? .darkAqua : .aqua) }
        let delegate: NSApplicationDelegate = options.isGallery ? GalleryApp(options: options) : AppDelegate(options: options)
        app.delegate = delegate
        withExtendedLifetime(delegate) { app.run() }
    }

    /// Slim scroll bars that show while scrolling, as Nova always had, also with a mouse connected. Who asked macOS
    /// to always show them still gets that.
    private static func useSlimScrollBars() {
        let key = "AppleShowScrollBars", defaults = UserDefaults.standard
        guard defaults.string(forKey: key) != "Always" else { return }
        let given = defaults.volatileDomain(forName: UserDefaults.argumentDomain)
        defaults.setVolatileDomain(given.merging([key: "WhenScrolling"]) { $1 }, forName: UserDefaults.argumentDomain)
    }
}
