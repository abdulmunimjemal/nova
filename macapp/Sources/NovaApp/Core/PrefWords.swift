import Foundation

/// The words of a setting. Settings without words of their own arrive named after their key; this makes such names
/// read well, whatever the key is.
nonisolated extension Prefs.Item {
    var title: String {
        var words = label
        words = words.replacing(/\bper \(minutes\)/, with: "per minute").replacing(/\(minutes\)(?=\s)/, with: "minimum")
        words = words.replacing(/\b(\w+) \1\b/.ignoresCase()) { $0.output.1 }
        words = words.replacing(/\b(mcp|url|id|fps|jpeg|api)\b/.ignoresCase()) { $0.output.0.uppercased() }
        return words.replacing(/\b(\w+) enabled$/) { $0.output.1 }
    }

    /// The help names the choices as they are stored ("live: ..."); they read as they do in the menu.
    var explanation: String {
        (choices ?? []).filter { !$0.isEmpty }.reduce(help) { text, choice in
            text.replacingOccurrences(of: "(^|[.:,] )\(NSRegularExpression.escapedPattern(for: choice)): ",
                                      with: "$1\(NSRegularExpression.escapedTemplate(for: Self.word(choice))): ",
                                      options: .regularExpression)
        }
    }

    static func word(_ raw: String) -> String {
        let text = raw.replacing("_", with: " ")
        return text.isEmpty ? "Default" : text.prefix(1).uppercased() + text.dropFirst()
    }

    func matches(_ search: String) -> Bool { "\(title) \(help) \(key)".localizedStandardContains(search) }
}
