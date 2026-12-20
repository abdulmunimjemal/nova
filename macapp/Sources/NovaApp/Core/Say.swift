import Foundation

/// Dates, durations and counts in plain words.
nonisolated enum Say {
    static func date(_ ts: Double) -> Date { Date(timeIntervalSince1970: ts) }

    static func time(_ ts: Double?) -> String {
        ts.map { date($0).formatted(date: .omitted, time: .shortened) } ?? ""
    }

    static func day(_ ts: Double, now: Date = .now, calendar: Calendar = .current) -> String {
        let day = date(ts)
        if calendar.isDate(day, inSameDayAs: now) { return "Today" }
        if let yesterday = calendar.date(byAdding: .day, value: -1, to: now),
           calendar.isDate(day, inSameDayAs: yesterday) { return "Yesterday" }
        let age = now.timeIntervalSince(day) / 86400
        if age > 0, age < 6.5 { return day.formatted(.dateTime.weekday(.wide)) }
        if calendar.component(.year, from: day) == calendar.component(.year, from: now) {
            return day.formatted(.dateTime.weekday(.wide).day().month(.wide))
        }
        return day.formatted(.dateTime.day().month(.wide).year())
    }

    static func moment(_ ts: Double) -> String {
        let name = day(ts)
        return name == "Today" ? time(ts) : "\(name), \(time(ts))"
    }

    /// Before something starts: "In 5 minutes", "Now", "Tomorrow, 09:30".
    static func until(_ ts: Double, now: Date = .now, calendar: Calendar = .current) -> String {
        let minutes = Int(((ts - now.timeIntervalSince1970) / 60).rounded(.up))
        if minutes < 1 { return "Now" }
        if minutes < 60 { return minutes == 1 ? "In 1 minute" : "In \(minutes) minutes" }
        let today = calendar.startOfDay(for: now), day = calendar.startOfDay(for: date(ts))
        return switch calendar.dateComponents([.day], from: today, to: day).day ?? 0 {
        case 0: "Today, \(time(ts))"
        case 1: "Tomorrow, \(time(ts))"
        default: "\(date(ts).formatted(.dateTime.weekday(.wide).day().month(.wide))), \(time(ts))"
        }
    }

    static func ago(_ ts: Double?, now: Date = .now) -> String {
        guard let ts else { return "" }
        if now.timeIntervalSince1970 - ts < 60 { return "just now" }
        let style = Date.RelativeFormatStyle(presentation: .named, unitsStyle: .wide)
        return date(ts).formatted(style)
    }

    /// A few letters for a narrow column: 5 m, 3 h, Fri.
    static func shortAgo(_ ts: Double, now: Date = .now) -> String {
        let age = now.timeIntervalSince1970 - ts
        if age < 3600 { return "\(max(1, Int((age / 60).rounded()))) m" }
        if age < 86400 { return "\(Int((age / 3600).rounded())) h" }
        return date(ts).formatted(.dateTime.weekday(.abbreviated))
    }

    static func due(_ ts: Double, isDone: Bool, now: Date = .now, calendar: Calendar = .current) -> (text: String, isLate: Bool) {
        let day = date(ts)
        if calendar.isDate(day, inSameDayAs: now) { return ("Today", false) }
        if let next = calendar.date(byAdding: .day, value: 1, to: now), calendar.isDate(day, inSameDayAs: next) {
            return ("Tomorrow", false)
        }
        return (day.formatted(.dateTime.weekday(.abbreviated).day().month(.abbreviated)), !isDone && day < now)
    }

    /// A due date as the engine gives it: epoch seconds, or a day like 2026-12-23. Other words stay as they are.
    static func due(_ value: JSONValue?) -> String {
        if let ts = value?.number { return due(ts, isDone: false).text }
        guard let text = value?.string, !text.isEmpty else { return "" }
        guard let day = try? Date(String(text.prefix(10)), strategy: .iso8601.year().month().day()) else { return text }
        // Read as midnight in UTC; noon keeps the same day in every time zone people live in.
        return due(day.timeIntervalSince1970 + 12 * 3600, isDone: false).text
    }

    static func size(bytes: Double) -> String { Int64(bytes).formatted(.byteCount(style: .file)) }

    static func seconds(_ s: Double) -> String {
        s < 60 ? "\(s.formatted(.number.precision(.fractionLength(1)))) s" : "\(Int(s) / 60) m \(Int(s) % 60) s"
    }

    /// Time into a call: 4:07, 1:02:30.
    static func clock(seconds: Double) -> String {
        let s = Int(max(0, seconds)), (h, m) = (s / 3600, s / 60 % 60)
        return h > 0 ? String(format: "%d:%02d:%02d", h, m, s % 60) : String(format: "%d:%02d", m, s % 60)
    }

    /// The length of a meeting: 45 min, 1 h 20 min.
    static func length(_ seconds: Double) -> String {
        let minutes = Int((seconds / 60).rounded())
        if minutes < 1 { return "Under a minute" }
        if minutes < 60 { return "\(minutes) min" }
        return minutes % 60 == 0 ? "\(minutes / 60) h" : "\(minutes / 60) h \(minutes % 60) min"
    }

    static func every(_ minutes: Int) -> String {
        if minutes < 60 { return "Every \(minutes) minutes" }
        if minutes == 60 { return "Every hour" }
        if minutes % 60 == 0 { return "Every \(minutes / 60) hours" }
        return "Every \(minutes / 60) h \(minutes % 60) min"
    }

    /// "Mon to Fri", or the days by name when they do not follow each other.
    static func days(_ names: [String]) -> String {
        let chosen = names.compactMap { weekdays.firstIndex(of: String($0.prefix(3))) }.sorted()
        guard let first = chosen.first, let last = chosen.last else { return "No days" }
        if chosen.count > 2, last - first == chosen.count - 1 { return "\(weekdays[first]) to \(weekdays[last])" }
        return chosen.map { weekdays[$0] }.joined(separator: ", ")
    }

    /// A rule as the engine keeps it ("at 8 if open; at most once"), as sentences.
    static func sentences(_ rule: String) -> String {
        let parts = rule.split(separator: ";").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        let text = parts.map { $0.prefix(1).uppercased() + $0.dropFirst() }.joined(separator: ". ")
        return text.isEmpty || ".!?".contains(text.last!) ? text : text + "."
    }

    static let weekdays = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

    /// "08:30" as a time today, and back.
    static func clock(_ text: String) -> Date? {
        let parts = text.split(separator: ":").compactMap { Int($0) }
        guard parts.count == 2 else { return nil }
        return Calendar.current.date(bySettingHour: parts[0], minute: parts[1], second: 0, of: .now)
    }

    static func clock(_ date: Date) -> String {
        let parts = Calendar.current.dateComponents([.hour, .minute], from: date)
        return String(format: "%02d:%02d", parts.hour ?? 0, parts.minute ?? 0)
    }
}
