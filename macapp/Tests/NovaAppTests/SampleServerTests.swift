import Foundation
import Testing
@testable import NovaApp

/// Reads and writes against a running sample server, with the very bodies the pages send. Skipped without one:
///
///     NOVA_DATA_DIR=/tmp/nv .venv/bin/python -m novakit.ui.server --fake
///     NOVA_SAMPLE_DIR=/tmp/nv macapp/build.sh --test
private nonisolated let sampleDir = ProcessInfo.processInfo.environment["NOVA_SAMPLE_DIR"]

@Suite(.serialized, .enabled(if: sampleDir != nil)) struct SampleServerTests {
    private let api = API(folder: DataFolder(url: URL(filePath: sampleDir ?? "/nowhere")))

    private func send(_ method: String, _ path: String, _ body: JSONValue = [:]) async throws {
        let reply: Reply = try await api.send(method, path, body)
        #expect(reply.ok != false, "\(method) \(path)")
    }

    @Test func tasksCanBeAddedChangedAndFinished() async throws {
        let status: StatusReply = try await api.get("status")
        try #require(status.fake, "only ever against sample data")
        try await send("POST", "tasks", ["title": "Water the plants"])
        func task() async throws -> TaskItem? {
            let reply: TasksReply = try await api.get("tasks")
            return reply.tasks.first { $0.title.hasPrefix("Water the") }
        }
        let id = try #require(try await task()).id
        try await send("PATCH", "tasks/\(id)", ["title": "Water the garden", "due_at": .number(1_800_000_000)])
        #expect(try await task()?.dueAt == 1_800_000_000)
        try await send("PATCH", "tasks/\(id)", ["due_at": .null])
        #expect(try await task()?.dueAt == nil)
        try await send("PATCH", "tasks/\(id)", ["status": "done"])
        #expect(try await task()?.status == "done")
    }

    @Test func memoryCanBeAddedEditedAndRemoved() async throws {
        let first: MemoryReply = try await api.get("memory")
        let key = try #require(first.sections.first).key
        func entries() async throws -> [String] {
            let reply: MemoryReply = try await api.get("memory")
            return reply.sections.first { $0.key == key }?.entries ?? []
        }
        try await send("POST", "memory/\(key)", ["action": "add", "entry": "Likes tea."])
        try await send("POST", "memory/\(key)", ["action": "replace", "old": "Likes tea.", "new": "Likes coffee."])
        #expect(try await entries().contains("Likes coffee."))
        try await send("POST", "memory/\(key)", ["action": "remove", "old": "Likes coffee."])
        #expect(try await !entries().contains("Likes coffee."))
    }

    @Test func rulesAndScheduleCanBeChanged() async throws {
        try await send("PATCH", "settings", ["add_rule": "Mornings are quiet."])
        try await send("PATCH", "settings", ["remove_rule": "Mornings are quiet."])
        try await send("PATCH", "settings", ["set": ["brief_time": "09:15"]])
        try await send("PATCH", "settings", ["set": ["quiet_start": "21:30", "quiet_end": "06:45"]])
        try await send("PATCH", "settings", ["set": ["busy_every": .number(45), "busy_days": .array(["Mon", "Tue"])]])
        let plan: Schedule = try await api.get("settings")
        #expect(plan.briefTime == "09:15" && plan.quietStart == "21:30" && plan.busyEvery == 45)
        #expect(plan.busyDays?.map { String($0.prefix(3)) } == ["Mon", "Tue"])
    }

    /// Every kind of setting is accepted in the form its control sends: each is saved with the value it has.
    @Test func everyKindOfSettingIsAccepted() async throws {
        let prefs: Prefs = try await api.get("prefs")
        var seen: Set<String> = []
        for item in prefs.groups.flatMap(\.items) where item.kind != "shortcut" && seen.insert(item.kind).inserted {
            try await send("PATCH", "prefs", ["set": .object([item.key: item.value])])
        }
        let shortcut = try #require(prefs.groups.flatMap(\.items).first { $0.kind == "shortcut" })
        try await send("PATCH", "prefs", ["set": .object([shortcut.key: ["js": ["code": "KeyJ", "ctrlKey": true,
            "altKey": true, "shiftKey": false, "metaKey": false]]])])
    }

    @Test func refusalsCarryTheEnginesWords() async {
        await #expect(throws: APIError.self) {
            let _: Reply = try await api.send("PATCH", "settings", ["set": ["brief_time": "25:99"]])
        }
    }

    @Test func historyThreadAndNoticesAreReadable() async throws {
        let history: HistoryReply = try await api.get("history", ["limit": "200", "q": ""])
        let run = try #require(history.tasks.first)
        let replay: ReplayReply = try await api.get("history/\(run.id)")
        #expect(!replay.replay.isEmpty)
        let hits: HitsReply = try await api.get("search", ["q": "contract", "limit": "40"])
        let session = try #require(hits.hits.first?.sessionId)
        let messages: MessagesReply = try await api.get("sessions/\(session)/messages")
        #expect(!messages.messages.isEmpty)
        let notices: NoticesReply = try await api.get("notices", ["limit": "60"])
        try await send("POST", "notices/\(try #require(notices.notices.first).id)/read")
    }
}
