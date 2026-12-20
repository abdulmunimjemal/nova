import Foundation

/// Nova's data folder: where the engine leaves its port, its window token and its sockets.
nonisolated struct DataFolder: Sendable {
    let url: URL

    static var current: DataFolder {
        let env = ProcessInfo.processInfo.environment["NOVA_DATA_DIR"] ?? ""
        if !env.isEmpty { return DataFolder(url: URL(filePath: (env as NSString).expandingTildeInPath)) }
        return DataFolder(url: URL.applicationSupportDirectory.appending(path: "Nova"))
    }

    func file(_ name: String) -> URL { url.appending(path: name) }
    var engineSocket: String { file("control.sock").path(percentEncoded: false) }
    var appSocket: String { file("menubar.sock").path(percentEncoded: false) }
    /// The old overlay keeps the mascot's place in the same file.
    var mascotPlace: URL { file("overlay.json") }
    var meetingPlaces: URL { file("meeting_panel.json") }

    /// Port and window token, read fresh for every request. The token is never stored, logged or shown.
    func connection() -> (port: Int, token: String)? {
        guard let port = read("ui.port").flatMap(Int.init), let token = read("ui.token"), !token.isEmpty
        else { return nil }
        return (port, token)
    }

    private func read(_ name: String) -> String? {
        (try? String(contentsOf: file(name), encoding: .utf8))?.trimmingCharacters(in: .whitespacesAndNewlines)
    }
}
