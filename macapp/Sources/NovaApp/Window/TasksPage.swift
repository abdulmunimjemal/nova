import SwiftUI

struct TasksPage: View {
    let model: AppModel
    let router: Router

    var body: some View {
        Loading(model: model, areas: ["tasks"]) { api in
            async let tasks: TasksReply = api.get("tasks")
            async let planned: PlannedReply = api.get("schedules")
            return Board(tasks: try await tasks.tasks, planned: try await planned.schedules)
        } content: { TaskBoard(model: model, router: router, tasks: $0.tasks, planned: $0.planned) }
    }
}

private nonisolated struct Board: Sendable { var tasks: [TaskItem]; var planned: [Planned] }

/// One thing they scheduled, with what happens next. Anything else about it is changed by asking Nova.
private struct PlannedRow: View {
    let item: Planned
    let change: (String, String) -> Void

    var body: some View {
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 3) {
                Text(item.title).font(.body(14, .medium)).foregroundStyle(item.paused ? Palette.ink3 : Palette.ink).lineLimit(1)
                Text("\(item.when) \u{00B7} \(next)").font(.body(12)).foregroundStyle(Palette.ink3).lineLimit(1)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            Button(item.paused ? "Resume" : "Pause") {
                change(item.paused ? "resume" : "pause", item.paused ? "On again" : "Paused")
            }
            .buttonStyle(.nova(.quiet, isSmall: true))
            Button("Remove") { change("remove", "Removed") }.buttonStyle(.nova(.quiet, isSmall: true))
        }
        .modifier(RowSpace())
        .help(item.what)
        .accessibilityElement(children: .contain)
    }

    private var next: String {
        if item.paused { return "Paused" }
        if let at = item.next { return "Next: \(Say.until(at).prefix(1).lowercased() + Say.until(at).dropFirst())" }
        return item.problem.isEmpty ? "None coming" : "No times found yet"
    }
}

private struct TaskBoard: View {
    let model: AppModel
    let router: Router
    let tasks: [TaskItem]
    let planned: [Planned]
    @ViewState private var draft = ""
    @ViewState private var showsDropped = false
    @ViewState private var showsAllDone = false
    @ViewState private var found: Int?

    var body: some View {
        PageScroll(page: .tasks) { width in
            PageHead(title: "Tasks",
                     about: "Nova adds tasks as you talk and checks your accounts. Only you can mark a task done.")
            HStack(spacing: 8) {
                NovaField(prompt: "Add a task", text: $draft, size: 14, radius: 10,
                          padding: EdgeInsets(top: 9, leading: 12, bottom: 9, trailing: 12), submit: add)
                Button(action: add) { Label { Text("Add") } icon: { IconView(.plus, size: 14) }.frame(height: 25) }
                    .buttonStyle(.nova(.primary))
            }
            .frame(maxWidth: 640)
            if !planned.isEmpty {
                TitledGroup(title: "Scheduled", remark: "Say what you want and when, or tell Nova to change one of these.") {
                    ForEach(planned) { item in
                        PlannedRow(item: item) { action, done in
                            Task { await model.change("PATCH", "schedules/\(item.id)", ["action": .string(action)], done: done) }
                        }
                    }
                }
            }
            let layout = width >= 800 ? AnyLayout(HStackLayout(alignment: .top, spacing: 20))
                : AnyLayout(VStackLayout(alignment: .leading, spacing: 26))
            layout {
                column("Active", "active", Palette.accent, empty: "Nothing active. Tasks you or Nova add show up here.")
                column("Waiting on you", "waiting_on_user", Palette.star, empty: "Nothing is waiting on you.")
                column("Done", "done", Palette.ok, empty: "Tasks you finish land here.")
            }
        }
        .onAppear { found = router.takeDetail().flatMap(Int.init) }
    }

    private func column(_ title: String, _ status: String, _ colour: Color, empty: String) -> some View {
        let all = sorted(status), dropped = status == "done" ? sorted("dropped") : []
        let shown = (status == "done" && !showsAllDone ? Array(all.prefix(8)) : all) + (showsDropped ? dropped : [])
        return VStack(alignment: .leading, spacing: 10) {
            ColumnHead(title: title, count: all.count, dot: colour)
            RowGroup {
                if shown.isEmpty {
                    Text(empty).font(.body(13)).foregroundStyle(Palette.ink3).multilineTextAlignment(.center)
                        .frame(maxWidth: .infinity).padding(.horizontal, 16).padding(.vertical, 22)
                }
                ForEach(shown) { task in
                    TaskRow(task: task, isFound: task.id == found) { fields, done in
                        Task { await model.change("PATCH", "tasks/\(task.id)", fields, done: done) }
                    }
                }
                if all.count > shown.count || !dropped.isEmpty {
                    HStack {
                        if status == "done", !showsAllDone, all.count > 8 {
                            Button("Show all \(all.count)") { showsAllDone = true }
                        }
                        if !dropped.isEmpty {
                            Button(showsDropped ? "Hide dropped" : "Show dropped (\(dropped.count))") { showsDropped.toggle() }
                        }
                    }
                    .buttonStyle(.nova(.quiet)).padding(.horizontal, 8).padding(.vertical, 6)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func sorted(_ status: String) -> [TaskItem] {
        tasks.filter { $0.status == status }.sorted {
            status == "done" || status == "dropped" ? ($0.updatedAt ?? 0) > ($1.updatedAt ?? 0)
                : ($0.dueAt ?? .infinity, -($0.updatedAt ?? 0)) < ($1.dueAt ?? .infinity, -($1.updatedAt ?? 0))
        }
    }

    private func add() {
        let title = draft.trimmingCharacters(in: .whitespaces)
        guard !title.isEmpty else { return }
        Task { if await model.change("POST", "tasks", ["title": .string(title)], done: "Added") != nil { draft = "" } }
    }
}

private struct TaskRow: View {
    let task: TaskItem
    let isFound: Bool
    let update: (JSONValue, String) -> Void
    @ViewState private var isHovered = false
    @ViewState private var draft: String?
    @FocusState private var isRenaming: Bool

    private var isDone: Bool { task.status == "done" }
    private var isOver: Bool { isDone || task.status == "dropped" }

    var body: some View {
        HStack(alignment: .top, spacing: 11) {
            Button { update(["status": isDone ? "active" : "done"], isDone ? "Moved back to Active" : "Done") } label: { check }
                .buttonStyle(.plain)
                .accessibilityLabel(isDone ? "Mark as not done" : "Mark as done")
            VStack(alignment: .leading, spacing: 3) {
                title
                if !task.details.isEmpty {
                    Text(task.details).font(.body(12.5)).lineSpacing(2).foregroundStyle(Palette.ink2).textSelection(.enabled)
                }
                facts
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(.horizontal, 14).padding(.vertical, 12)
        .background(isFound ? Palette.starSoft : .clear)
        .contentShape(.rect)
        .overlay(alignment: .bottomTrailing) { if isHovered, !moves.isEmpty { actions } }
        .onHover { isHovered = $0 }
        .contextMenu {
            Button("Rename") { rename() }
            ForEach(moves, id: \.title) { move in Button(move.title) { update(move.change, move.done) } }
        }
        .accessibilityElement(children: .contain)
    }

    private var check: some View {
        ZStack {
            Circle().fill(isDone ? Palette.ok : .clear).strokeBorder(isDone ? Palette.ok : Palette.ink3.opacity(0.55), lineWidth: 1.5)
            if isDone { Image(systemName: "checkmark").font(.system(size: 9, weight: .bold)).foregroundStyle(Palette.surface) }
        }
        .frame(width: 20, height: 20).contentShape(.circle)
    }

    @ViewBuilder private var title: some View {
        if draft != nil {
            TextField("Task title", text: Binding(get: { draft ?? "" }, set: { draft = $0 }), axis: .vertical)
                .textFieldStyle(.plain).font(.body(14, .medium)).focused($isRenaming)
                .padding(.horizontal, 6).padding(.vertical, 2).fieldFace(isFocused: true, radius: 6).padding(.horizontal, -6)
                .onSubmit(finish)
                .onExitCommand { draft = nil }
                .onChange(of: isRenaming) { if !isRenaming { finish() } }
                .onAppear { isRenaming = true }
        } else {
            Button(action: rename) {
                Text(task.title).font(.body(14, .medium)).lineSpacing(2).multilineTextAlignment(.leading)
                    .foregroundStyle(isOver ? Palette.ink3 : Palette.ink)
                    .strikethrough(isOver, color: Palette.ink3.opacity(0.6))
            }
            .buttonStyle(.plain).help("Click to rename")
        }
    }

    private func rename() { draft = task.title }
    private func finish() {
        let name = (draft ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        if draft != nil, !name.isEmpty, name != task.title { update(["title": .string(name)], "Renamed") }
        draft = nil
    }

    @ViewBuilder private var facts: some View {
        let due = task.dueAt.map { dueChip($0) }
        if due != nil || task.source == "nova" || isOver {
            HStack(spacing: 6) {
                due
                if task.source == "nova" { Chip("From Nova", .nova) }
                if isOver {
                    Text("\(isDone ? "Done" : "Dropped") \(Say.ago(task.updatedAt))").font(.body(11.5)).foregroundStyle(Palette.ink3)
                }
            }
            .padding(.top, 2)
        }
    }

    private func dueChip(_ ts: Double) -> Chip {
        let due = Say.due(ts, isDone: isDone)
        if due.isLate { return Chip("Overdue, \(due.text)", .late) }
        let isNear = due.text == "Today" || due.text == "Tomorrow"
        return Chip("Due \(isNear ? due.text.lowercased() : due.text)", isNear && !isOver ? .soon : .plain)
    }

    private struct Move { var title: String; var change: JSONValue; var done: String }
    private var moves: [Move] {
        switch task.status {
        case "active": [Move(title: "Move to Waiting on you", change: ["status": "waiting_on_user"], done: "Moved to Waiting on you"),
                        Move(title: "Drop", change: ["status": "dropped"], done: "Dropped")]
        case "waiting_on_user": [Move(title: "Move to Active", change: ["status": "active"], done: "Moved to Active"),
                                 Move(title: "Drop", change: ["status": "dropped"], done: "Dropped")]
        case "dropped": [Move(title: "Restore", change: ["status": "active"], done: "Restored")]
        default: []
        }
    }

    private var actions: some View {
        HStack(spacing: 2) {
            ForEach(moves, id: \.title) { move in
                Button(move.title) { update(move.change, move.done) }.buttonStyle(.nova(.quiet, isSmall: true))
            }
        }
        .padding(2)
        .background {
            RoundedRectangle(cornerRadius: 9).fill(Palette.surface).strokeBorder(Palette.line2, lineWidth: 0.5)
                .shadow(color: Palette.shadow.opacity(0.12), radius: 6, y: 3)
        }
        .padding(8)
        .transition(.opacity)
    }
}
