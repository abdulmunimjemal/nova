import Foundation

// What the engine's API sends (novakit/ui/README.md). Times are epoch seconds.

nonisolated struct Reply: Decodable, Sendable {
    var ok: Bool?
    var changed: Bool?
    var cancelled: Bool?
    var message: String?
    var error: String?
    var unreachable: Bool?
    var enabled: Bool?
    var available: Bool?
    var version: String?
    var seconds: Double?
}

nonisolated struct StatusReply: Decodable, Sendable {
    struct Engine: Decodable, Sendable { var ok: Bool?; var listening: Bool?; var state: String?; var mode: String? }
    struct Live: Decodable, Sendable { var state: String?; var mode: String? }
    var fake: Bool
    var nova: Engine
    var state: Live
}

nonisolated struct EventsReply: Decodable, Sendable {
    struct Event: Decodable, Sendable { var v: Int; var kind: String; var data: JSONValue? }
    var version: Int
    var areas: [String]
    var events: [Event]
    var state: StatusReply.Live
}

nonisolated struct ThreadReply: Decodable, Sendable { var sessions: [Session]; var hasMore: Bool }
nonisolated struct MessagesReply: Decodable, Sendable { var messages: [Message] }
nonisolated struct HitsReply: Decodable, Sendable { var hits: [Hit] }
nonisolated struct TasksReply: Decodable, Sendable { var tasks: [TaskItem] }
nonisolated struct PlannedReply: Decodable, Sendable { var schedules: [Planned] }
nonisolated struct MemoryReply: Decodable, Sendable { var sections: [MemoryPart] }
nonisolated struct SkillsReply: Decodable, Sendable { var skills: [Skill] }
nonisolated struct SkillReply: Decodable, Sendable { var text: String }
nonisolated struct NoticesReply: Decodable, Sendable { var notices: [Notice] }
nonisolated struct HistoryReply: Decodable, Sendable { var tasks: [RunRecord] }
nonisolated struct ReplayReply: Decodable, Sendable { var replay: String }

nonisolated struct Session: Decodable, Identifiable, Equatable, Sendable {
    var id: Int
    var title: String
    var started: Double?
    var messages: [Message]?
}

nonisolated struct Message: Decodable, Identifiable, Equatable, Sendable {
    var id: Int
    var ts: Double?
    var role: String
    var text: String
    var isAction: Bool { role == "event" || role == "tool" }
}

nonisolated struct Hit: Decodable, Identifiable, Equatable, Sendable {
    var sessionId: Int?
    var messageId: Int?
    var ts: Double?
    var role: String
    var snippet: String
    var sessionTitle: String
    var id: String { "\(sessionId ?? 0)-\(messageId ?? 0)-\(role)" }
}

nonisolated struct TaskItem: Decodable, Identifiable, Equatable, Sendable {
    var id: Int
    var title: String
    var details: String
    var status: String
    var source: String
    var dueAt: Double?
    var updatedAt: Double?
}

/// Something the user scheduled: a reminder, or a request that runs at its time.
nonisolated struct Planned: Decodable, Identifiable, Equatable, Sendable {
    var id: Int
    var title: String
    var when: String
    var what: String
    var next: Double?
    var paused: Bool
    var problem: String
}

nonisolated struct MemoryPart: Decodable, Identifiable, Equatable, Sendable {
    var key: String
    var label: String
    var hint: String
    var entries: [String]
    var chars: Int
    var limit: Int
    var id: String { key }
    var fullness: Double { limit > 0 ? min(1, Double(chars) / Double(limit)) : 0 }
}

nonisolated struct Skill: Decodable, Identifiable, Hashable, Sendable {
    var name: String
    var description: String
    var uses: Int
    var updated: Double?
    var id: String { name }
    var times: String { uses == 1 ? "1 time" : "\(uses) times" }
    var title: String {
        let words = name.replacing("-", with: " ").replacing("_", with: " ")
        return words.prefix(1).uppercased() + words.dropFirst()
    }
}

nonisolated struct Notice: Decodable, Identifiable, Equatable, Sendable {
    var id: Int
    var kind: String
    var title: String
    var body: String
    var urgency: String
    var ts: Double?
    var read: Bool
    var isUrgent: Bool { urgency == "high" || urgency == "urgent" }
}

nonisolated struct Schedule: Decodable, Equatable, Sendable {
    struct Account: Decodable, Identifiable, Equatable, Sendable {
        var key: String; var label: String; var what: String; var enabled: Bool?
        var id: String { key }
    }
    struct Change: Decodable, Equatable, Sendable { var ts: Double?; var text: String; var by: String }
    var briefEnabled: Bool?
    var briefTime: String?
    var briefRule: String?
    var quietStart: String?
    var quietEnd: String?
    var urgentInQuiet: Bool?
    var checksEnabled: Bool?
    var busyEvery: Int?
    var busyDays: [String]?
    var busyStart: String?
    var busyEnd: String?
    var otherEvery: Int?
    var speakPolicy: String?
    var rules: [String]?
    var accounts: [Account]
    var changes: [Change]
}

nonisolated struct Prefs: Decodable, Equatable, Sendable {
    struct Group: Decodable, Identifiable, Equatable, Sendable {
        var id: String; var title: String; var about: String; var items: [Item]
    }
    struct Condition: Decodable, Equatable, Sendable { var key: String; var value: JSONValue }
    struct Swatch: Decodable, Identifiable, Equatable, Sendable { var id: String; var name: String; var hex: String }
    struct Item: Decodable, Identifiable, Equatable, Sendable {
        var key: String
        var label: String
        var help: String
        var kind: String
        var value: JSONValue
        var choices: [String]?
        var min: Double?
        var max: Double?
        var step: Double?
        var display: String?
        /// The named colours of a "colour" or "swatches" setting.
        var swatches: [Swatch]?
        /// What each choice is called, in the choices' order.
        var names: [String]?
        /// Shown only while another setting has this value.
        var showIf: Condition?
        var id: String { key }
    }
    var groups: [Group]
    var sample: Bool
    /// How Nova looks now, as the app draws it (MascotLook), and a random avatar as a settings change.
    var look: JSONValue?
    var surprise: [String: JSONValue]?
}

nonisolated struct PermissionsReply: Decodable, Equatable, Sendable {
    struct Row: Decodable, Identifiable, Equatable, Sendable {
        var name: String; var ok: Bool; var why: String
        var id: String { name }
    }
    var permissions: [Row]
    var allOk: Bool
}

nonisolated struct LoginReply: Decodable, Equatable, Sendable { var enabled: Bool }
nonisolated struct MicrophonesReply: Decodable, Sendable {
    struct Mic: Decodable, Sendable { var name: String }
    var microphones: [Mic]
}
nonisolated struct UpdateReply: Decodable, Equatable, Sendable {
    var version: String?; var previous: String?; var canRollback: Bool?
}

nonisolated struct DoctorReply: Decodable, Sendable {
    struct Piece: Decodable, Sendable { var name: String; var ok: Bool; var detail: String? }
    var fixes: [String]
    var pieces: [Piece]
    var agents: [LocalModelsReply.Agent]?
}

/// The model in use and the agent tools found on this Mac.
nonisolated struct LocalModelsReply: Decodable, Sendable {
    struct Current: Decodable, Sendable { var provider: String; var model: String; var hasKey: Bool; var key: String }
    struct Agent: Decodable, Identifiable, Sendable {
        var id: String; var account: String; var binary: String; var words: String; var route: String?
    }
    var model: Current
    var agents: [Agent]
}

nonisolated struct CatalogReply: Decodable, Sendable {
    struct Model: Decodable, Identifiable, Sendable {
        var id: String; var name: String; var maker: String; var tag: String; var recommended: Bool
    }
    var vendor: String
    var name: String
    var models: [Model]
    var inSettings: String?
    var date: String?
    var error: String?
}

nonisolated struct ModelCheckReply: Decodable, Sendable {
    var ok: Bool; var title: String?; var detail: String?; var fix: String?
}

nonisolated struct LiveReply: Decodable, Equatable, Sendable {
    struct Hints: Decodable, Equatable, Sendable { var talk: String?; var talkSolo: Bool?; var wake: String? }
    struct Offer: Decodable, Equatable, Sendable { var note: String }
    struct Update: Decodable, Equatable, Sendable { var version: String }
    struct Recent: Decodable, Identifiable, Equatable, Sendable {
        var id: String; var title: String?; var state: String?; var started: Double?; var duration: Double?
    }
    var running: Bool
    var listening: Bool
    var state: String
    var awake: Bool
    var problems: [String]
    var task: LiveTask?
    var recent: [Recent]
    var offer: Offer?
    var update: Update?
    var hints: Hints?
}

nonisolated struct Step: Decodable, Equatable, Sendable {
    var text: String
    var status: String
    var ms: Double?
}

/// The request Nova is working on now.
nonisolated struct LiveTask: Decodable, Equatable, Sendable {
    var id: String
    var title: String
    var started: Double?
    var elapsed: Double?
    var waiting: Bool?
    var steps: [Step]
    /// The step to show: the one waiting for a yes, the one running, else the last one finished.
    var current: Step? {
        steps.first { $0.status == "waiting" } ?? steps.last { $0.status == "active" }
            ?? steps.last { $0.status == "done" }
    }
}

/// A finished task with its timings, for History.
nonisolated struct RunRecord: Decodable, Identifiable, Equatable, Sendable {
    struct Clocks: Decodable, Equatable, Sendable {
        var observation: Double?; var transport: Double?; var inference: Double?
        var dispatch: Double?; var appResponse: Double?; var feedback: Double?
        /// In order: see, send, think, act, app, check. Milliseconds.
        var all: [Double] { [observation, transport, inference, dispatch, appResponse, feedback].map { $0 ?? 0 } }
    }
    struct Action: Decodable, Equatable, Sendable {
        var text: String?; var command: String?; var ok: Bool?; var waitedMs: Double?; var clocks: Clocks?
    }
    var id: String
    var title: String?
    var source: String?
    var mode: String?
    var state: String?
    var started: Double?
    var duration: Double?
    var notes: [String]?
    var actions: [Action]?
    var steps: [Step]?
}
