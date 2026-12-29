import Foundation

/// The engine starts this app and writes one JSON object per line to its standard input: the protocol of
/// novakit/ui/overlay/nova_overlay.py. The pipe closing means the engine is gone, so the app goes too.
nonisolated enum EnginePipe {
    enum Line: Equatable, Sendable {
        case mood(Mood), level(Double), caption(String), alarm(String), mode(active: Bool), show, quit
        /// How the mascot is to look (MascotLook).
        case look(JSONValue)
        /// A feeling by name; empty clears it.
        case feel(String)
        /// The loudness of a piece of Nova's voice: it starts `start` seconds from now, one value every `every`.
        case talk(start: Double, every: Double, levels: [Double])
    }

    /// One object can carry several keys. Unknown keys are ignored, so an older app works with a newer engine.
    static func parse(_ data: Data) -> [Line] {
        guard let line = try? JSONDecoder().decode(JSONValue.self, from: data) else { return [] }
        var out: [Line] = []
        if let name = line["state"]?.string, let mood = Mood(rawValue: name) { out.append(.mood(mood)) }
        if let level = line["level"]?.number { out.append(.level(level)) }
        if let talk = line["talk"], let start = talk["in"]?.number, let every = talk["every"]?.number, every > 0,
           case .array(let values)? = talk["levels"] {
            out.append(.talk(start: start, every: every, levels: values.compactMap(\.number)))
        }
        if let look = line["look"] { out.append(.look(look)) }
        if let name = line["feel"]?.string { out.append(.feel(name)) }
        if let text = line["caption"]?.string { out.append(.caption(text)) }
        if let text = line["alarm"]?.string { out.append(.alarm(text)) }
        if let mode = line["mode"]?.string { out.append(.mode(active: mode == "active")) }
        if line["show"]?.bool == true { out.append(.show) }
        if line["quit"]?.bool == true { out.append(.quit) }
        return out
    }

    static func follow(_ handle: @escaping @MainActor (Line) -> Void) {
        Thread.detachNewThread {
            var reader = LineReader(fd: STDIN_FILENO)
            while let data = reader.next() {
                for line in parse(data) { DispatchQueue.main.async { handle(line) } }
            }
            DispatchQueue.main.async { handle(.quit) }
        }
    }
}
