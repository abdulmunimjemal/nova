import AppKit
import Observation

/// The app's one source of truth: the link to the engine, the live moment and the data behind each page.
@Observable
final class AppModel {
    enum Link { case connecting, online, offline }
    enum Listening { case on, everything, paused }

    let api: API
    /// The call Nova is helping with, if any.
    let meeting: MeetingModel

    private(set) var link = Link.connecting
    private(set) var moment = Moment()
    private(set) var isSample = false
    private(set) var unread = 0
    private(set) var waiting = 0
    /// How many times each area of the engine's data has changed. Pages reload when their areas move.
    private(set) var revisions: [String: Int] = [:]
    var flash: Flash?

    private var listens = true
    private var hearsEverything = false
    /// The engine that started this app sends states over a pipe, in order; then the event stream's are ignored.
    @ObservationIgnored var hasPipe = false
    @ObservationIgnored private var version = 0
    @ObservationIgnored private var watcher: Task<Void, Never>?
    @ObservationIgnored private var taskPoll: Task<Void, Never>?

    struct Flash: Equatable, Identifiable {
        let id = UUID()
        var text: String
        var isProblem = false
    }

    init(folder: DataFolder) {
        api = API(folder: folder)
        meeting = MeetingModel(api: api)
    }

    var listening: Listening { !listens ? .paused : hearsEverything ? .everything : .on }
    /// A page has shown its data at least once (development pictures wait for it).
    @ObservationIgnored var hasLoadedPage = false
    /// A closed window keeps its pages, and their polling loops look here.
    @ObservationIgnored var isWindowClosed = false

    var isOnline: Bool { link == .online }

    var stateText: String {
        switch link {
        case .connecting: "Connecting"
        case .offline: "Nova is not running"
        case .online: listening == .paused ? "Listening is paused" : moment.sentence
        }
    }

    // MARK: Live updates

    func start() {
        guard watcher == nil else { return }
        watcher = Task { [weak self] in
            while !Task.isCancelled {
                guard let self else { return }
                let wait = await self.followEvents()
                try? await Task.sleep(for: .seconds(wait))
            }
        }
    }

    /// One round of the long poll. Returns how long to wait before the next.
    private func followEvents() async -> Double {
        do {
            let isFirst = version == 0 || link != .online
            let reply: EventsReply = try await api.get("events", isFirst ? ["timeout": "0"] :
                ["since": String(version), "timeout": "25"], timeout: 40)
            let restarted = reply.version < version
            // The server keeps only the last events; fewer than the versions passed means some are lost.
            let hasGap = reply.version - version > reply.events.count || reply.areas.contains("all")
            version = reply.version
            if isFirst || restarted {
                await refreshStatus()
                link = .online
                bump(["all"])
                await meeting.reload()
            } else {
                let changed = take(reply.events)
                // A card can change ten times a second; the pages only hear of what they show.
                let areas = Set(reply.areas).subtracting(["meeting"]).union(changed)
                if !areas.isEmpty { bump(Array(areas)) }
                if hasGap { await meeting.reload() }
            }
            if !hasPipe, let name = reply.state.state, let mood = Mood(rawValue: name) { enter(mood) }
            if let mode = reply.state.mode { hearsEverything = mode == "active" }
            return 0
        } catch is CancellationError {
            return 0
        } catch {
            if link != .offline {
                link = .offline
                if !hasPipe { moment = Moment() }
                stopTaskPoll()
            }
            return 2
        }
    }

    /// Returns the areas of the main window the meeting events touched.
    private func take(_ events: [EventsReply.Event]) -> Set<String> {
        var areas: Set<String> = []
        for event in events {
            if event.kind.hasPrefix("meeting."), let data = event.data { areas.formUnion(meeting.take(event.kind, data)) }
        }
        return areas
    }

    func bump(_ areas: [String]) {
        for area in areas { revisions[area, default: 0] += 1 }
        if !Set(areas).isDisjoint(with: ["all", "tasks", "notices"]) { Task { await refreshCounts() } }
        if areas.contains("live") { Task { await refreshTask() } }
    }

    func revision(of areas: [String]) -> Int {
        (areas + ["all"]).reduce(0) { $0 + (revisions[$1] ?? 0) }
    }

    func refreshStatus() async {
        guard let status: StatusReply = try? await api.get("status") else { return }
        isSample = status.fake
        listens = status.nova.listening ?? true
        if let mode = status.nova.mode { hearsEverything = mode == "active" }
        if !hasPipe, let name = status.state.state ?? status.nova.state, let mood = Mood(rawValue: name) { enter(mood) }
    }

    private func refreshCounts() async {
        async let notices: NoticesReply = api.get("notices", ["unread_only": "1", "limit": "99"])
        async let tasks: TasksReply = api.get("tasks", ["status": "waiting_on_user"])
        if let list = try? await notices { unread = list.notices.count }
        if let list = try? await tasks { waiting = list.tasks.count }
    }

    // MARK: The live moment

    func enter(_ mood: Mood) {
        if moment.mood != mood { moment.enter(mood) }
        switch mood {
        case .thinking, .acting, .speaking: followTask()
        default: stopTaskPoll()
        }
    }

    func setAlarm(_ text: String) { moment.alarm = text }
    func setMode(active: Bool) { hearsEverything = active }
    func setListening(_ on: Bool) { listens = on }

    /// While Nova works, read its step list. The engine also announces changes, but only where history is on.
    private func followTask() {
        guard taskPoll == nil else { return }
        taskPoll = Task { [weak self] in
            while !Task.isCancelled {
                await self?.refreshTask()
                try? await Task.sleep(for: .milliseconds(600))
            }
        }
    }

    private func stopTaskPoll() {
        taskPoll?.cancel()
        taskPoll = nil
    }

    private func refreshTask() async {
        guard moment.mood == .thinking || moment.mood == .acting || moment.mood == .speaking,
              let live: LiveReply = try? await api.get("live"), moment.mood != .sleeping else { return }
        if moment.task != live.task { moment.task = live.task }
    }

    // MARK: Actions

    /// Run a change and say how it went. `done` is shown only when something changed.
    @discardableResult
    func change(_ method: String, _ path: String, _ body: JSONValue = [:], done: String = "") async -> Reply? {
        do {
            let reply: Reply = try await api.send(method, path, body)
            if reply.ok == false, reply.cancelled != true {
                show(reply.error ?? reply.message ?? "Nothing changed.", isProblem: true)
            } else {
                let note = reply.message ?? ""
                if !(note.isEmpty && done.isEmpty) { show(note.isEmpty ? done : note) }
            }
            return reply
        } catch is CancellationError {
            return nil
        } catch {
            show(error.localizedDescription, isProblem: true)
            return nil
        }
    }

    func show(_ text: String, isProblem: Bool = false) {
        flash = Flash(text: text, isProblem: isProblem)
        NSAccessibility.post(element: NSApp as Any, notification: .announcementRequested,
                             userInfo: [.announcement: text, .priority: NSAccessibilityPriorityLevel.high.rawValue])
    }

    /// A typed request: it takes the same path as speech. Returns the problem, if any.
    func ask(_ text: String) async -> String? {
        do {
            let reply: Reply = try await api.send("POST", "ask", ["text": .string(text)])
            return reply.ok == true ? nil : reply.error ?? "Nova did not take it."
        } catch {
            return error.localizedDescription
        }
    }

    func stop() { Task { await change("POST", "control", ["cmd": "stop"]) } }
    func retry() { Task { await change("POST", "control", ["cmd": "retry"]) } }
    func briefNow() {
        Task { await change("POST", "control", ["cmd": "brief_now"], done: "Nova is putting your brief together.") }
    }

    func talk(_ on: Bool) {
        Task { await change("POST", "control", ["cmd": "listen", "on": .bool(on)]) }
    }

    func togglePause() {
        let resume = listening == .paused
        listens = resume                       // at once; the status read below corrects it
        Task {
            await change("POST", "control", ["cmd": resume ? "resume_listening" : "pause_listening"])
            await refreshStatus()
        }
    }

    func toggleEverything() {
        hearsEverything.toggle()
        let mode: JSONValue = hearsEverything ? "active" : "passive"
        command(["cmd": "listen_mode", "mode": mode]) { [weak self] reply in
            if reply?["ok"]?.bool != true { self?.show("Nova is not running.", isProblem: true) }
            Task { await self?.refreshStatus() }
        }
    }

    /// Commands the HTTP API does not carry go straight to the engine's socket, off the main thread.
    func command(_ command: JSONValue, then: @escaping @MainActor (JSONValue?) -> Void = { _ in }) {
        let path = api.folder.engineSocket
        Task.detached {
            let reply = LocalSocket.send(command, to: path)
            await then(reply)
        }
    }
}
