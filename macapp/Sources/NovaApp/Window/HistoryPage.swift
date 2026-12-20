import SwiftUI

/// What Nova did, task by task: the list at the left, the chosen one with its timings at the right.
struct HistoryPage: View {
    let model: AppModel
    let router: Router
    @ViewState private var search = ""
    @ViewState private var query = ""

    var body: some View {
        Loading(model: model, areas: ["history"], key: query) { [query] api in
            try await api.get("history", query.isEmpty ? ["limit": "200"] : ["limit": "200", "q": query]) as HistoryReply
        } content: { RunShelf(model: model, router: router, runs: $0.tasks, isSearch: !query.isEmpty) }
            .search($search, "Search tasks")
            .task(id: search) {
                if !search.isEmpty { try? await Task.sleep(for: .milliseconds(220)) }
                if !Task.isCancelled { query = search.trimmingCharacters(in: .whitespaces) }
            }
    }
}

private struct RunShelf: View {
    let model: AppModel
    let router: Router
    let runs: [RunRecord]
    let isSearch: Bool
    @ViewState private var chosen: String?
    @ViewState private var width: CGFloat = 900

    private var isWide: Bool { width >= 720 }

    var body: some View {
        let run = runs.first { $0.id == chosen } ?? runs.first
        VStack(alignment: .leading, spacing: 16) {
            PageHead(title: "History", about: "Every task, each action with its six clocks: seeing the screen, sending, "
                     + "thinking, acting, the app answering, and checking the result.")
                .padding(.top, 8)
            if runs.isEmpty {
                EmptyPage(isSearch ? "No tasks match your search."
                          : "No tasks yet. What Nova does for you shows up here, with how long each step took.")
                Spacer(minLength: 0)
            } else {
                HStack(alignment: .top, spacing: 24) {
                    ScrollView { list(selected: isWide ? run?.id : nil).padding(.bottom, 40) }
                        .scrollIndicators(.never)
                        .frame(width: isWide ? 280 : nil)
                    if isWide, let run {
                        ScrollView {
                            RunView(model: model, run: run).id(run.id)
                                .padding(EdgeInsets(top: 22, leading: 24, bottom: 22, trailing: 24))
                                .card()
                                .padding(EdgeInsets(top: 4, leading: 16, bottom: 40, trailing: 16))
                        }
                        .padding(.horizontal, -16)        // room for the card's shadow
                    }
                }
            }
        }
        .padding(.horizontal, pageGap(width))
        .frame(maxWidth: Page.history.column).frame(maxWidth: .infinity, maxHeight: .infinity)
        .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { width = $0 }
        .onAppear { chosen = router.takeDetail() }
    }

    private func list(selected: String?) -> some View {
        LazyVStack(alignment: .leading, spacing: 2) {
            ForEach(days, id: \.name) { day in
                Text(day.name).font(.round(12)).foregroundStyle(Palette.ink3)
                    .padding(EdgeInsets(top: 10, leading: 10, bottom: 4, trailing: 8))
                    .accessibilityAddTraits(.isHeader)
                ForEach(day.runs) { run in
                    RunRow(run: run, isOn: run.id == selected) { open(run) }
                }
            }
        }
    }

    private func open(_ run: RunRecord) {
        chosen = run.id
        guard !isWide else { return }
        router.sheet = SidePanel("Task") { ScrollView { RunView(model: model, run: run).padding(24) } }
    }

    private struct Day { var name: String; var runs: [RunRecord] }
    private var days: [Day] {
        var out: [Day] = []
        for run in runs {
            let name = Say.day(run.started ?? 0)
            let group = name == "Today" || name == "Yesterday" ? name : "Earlier"
            if out.last?.name == group { out[out.count - 1].runs.append(run) } else { out.append(Day(name: group, runs: [run])) }
        }
        return out
    }
}

private struct RunRow: View {
    let run: RunRecord
    let isOn: Bool
    let open: () -> Void
    @ViewState private var isHovered = false

    /// Today and yesterday stand above the row already.
    private var when: String {
        let start = run.started ?? 0
        return ["Today", "Yesterday"].contains(Say.day(start)) ? Say.time(start) : Say.moment(start)
    }

    var body: some View {
        Button(action: open) {
            HStack(spacing: 9) {
                Dot(colour: run.state == "done" ? Palette.ok : Palette.danger, size: 8)
                VStack(alignment: .leading, spacing: 1) {
                    Text(run.title ?? "").font(.body(13.5, .medium)).lineLimit(1)
                    Text("\(when)\(run.mode == "dry run" ? ", dry run" : "")")
                        .font(.body(11.5)).foregroundStyle(Palette.ink3).lineLimit(1)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                Text(Say.seconds(run.duration ?? 0)).font(.mono(11.5)).foregroundStyle(Palette.ink3)
            }
            .padding(.horizontal, 10).padding(.vertical, 7)
            .background(isOn ? Palette.accentSoft2 : isHovered ? Palette.fill : .clear, in: .rect(cornerRadius: 9, style: .continuous))
            .contentShape(.rect)
        }
        .buttonStyle(.plain)
        .onHover { isHovered = $0 }
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(isOn ? .isSelected : [])
    }
}

/// One task: its facts, and each action as a bar of where its time went.
private struct RunView: View {
    let model: AppModel
    let run: RunRecord
    @ViewState private var showsSteps = false

    private static let clocks: [(name: String, colour: Color)] = [
        ("See", Palette.ink3), ("Send", Palette.ink3.opacity(0.5)), ("Think", Palette.accent),
        ("Act", Palette.sun.mix(with: Palette.accent, by: 0.55)), ("App", Palette.sky), ("Check", Palette.sky.opacity(0.45)),
    ]

    var body: some View {
        let actions = run.actions ?? []
        VStack(alignment: .leading, spacing: 14) {
            VStack(alignment: .leading, spacing: 4) {
                Text(run.title ?? "").font(.round(19)).textSelection(.enabled).accessibilityAddTraits(.isHeader)
                Text(about(actions)).font(.body(12.5)).foregroundStyle(Palette.ink2)
            }
            if let notes = run.notes, !notes.isEmpty {
                Text(notes.joined(separator: " ")).foregroundStyle(Palette.ink2)
                    .padding(.horizontal, 12).padding(.vertical, 10).frame(maxWidth: .infinity, alignment: .leading)
                    .background(Palette.fill, in: .rect(cornerRadius: 10))
            }
            if actions.isEmpty {
                Text("No actions: Nova answered in words.").foregroundStyle(Palette.ink3)
            } else {
                legend
                let longest = max(1, actions.map { ($0.clocks?.all ?? []).reduce(0, +) }.max() ?? 1)
                VStack(spacing: 0) {
                    ForEach(Array(actions.enumerated()), id: \.offset) { index, action in
                        if index > 0 { Hairline() }
                        row(index + 1, action, longest: longest)
                    }
                }
            }
            if let steps = run.steps, !steps.isEmpty {
                DisclosureGroup("Steps", isExpanded: $showsSteps) {
                    VStack(alignment: .leading, spacing: 7) {
                        ForEach(Array(steps.enumerated()), id: \.offset) { _, step in
                            HStack(spacing: 9) { mark(step.status == "done"); Text(step.text) }
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading).padding(.top, 8).padding(.leading, 18)
                }
                .font(.body(13)).foregroundStyle(Palette.ink2)
            }
            HStack(spacing: 8) {
                Button("Replay as dry run", action: replay)
                    .help("Asks Nova again with this request. Nothing is clicked, typed, opened or sent.")
                Button("Copy log", action: copy)
            }
            .buttonStyle(.nova).padding(.top, 4)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func about(_ actions: [RunRecord.Action]) -> String {
        let waited = actions.reduce(0) { $0 + ($1.waitedMs ?? 0) } / 1000
        let length = Say.seconds(run.duration ?? 0) + (waited > 0 ? ", \(Say.seconds(waited)) of it waiting for you" : "")
        return ["\(Say.day(run.started ?? 0)) \(Say.time(run.started))", run.mode == "dry run" ? "Dry run" : "Live",
                run.source == "typed" ? "Typed" : "Spoken", actions.count == 1 ? "1 action" : "\(actions.count) actions", length]
            .joined(separator: " \u{00B7} ")
    }

    private func mark(_ isGood: Bool) -> Dot { Dot(colour: isGood ? Palette.ok : Palette.danger, size: 8) }

    private var legend: some View {
        HStack(spacing: 12) {
            ForEach(Self.clocks, id: \.name) { key($0.name) { $0 }.foregroundStyle($0.colour) }
            key("Waited for you") { $0 }.foregroundStyle(Palette.star)
        }
        .accessibilityHidden(true)
    }

    private func key(_ name: String, _ style: (RoundedRectangle) -> some Shape) -> some View {
        HStack(spacing: 5) {
            style(RoundedRectangle(cornerRadius: 2)).frame(width: 8, height: 8)
            Text(name).font(.body(11.5)).foregroundStyle(Palette.ink2)
        }
    }

    private func row(_ number: Int, _ action: RunRecord.Action, longest: Double) -> some View {
        let times = action.clocks?.all ?? [], total = times.prefix(5).reduce(0, +) / 1000, isGood = action.ok != false
        let words = action.text ?? action.command ?? ""
        return HStack(spacing: 12) {
            Text("\(number)").font(.mono(11.5)).foregroundStyle(Palette.ink3).frame(width: 16, alignment: .trailing)
            VStack(alignment: .leading, spacing: 1) {
                Text(words).font(.body(13, .medium)).lineLimit(2)
                if let command = action.command, command != words {
                    Text(command).font(.mono(11)).foregroundStyle(Palette.ink3).lineLimit(1)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            mark(isGood)
            GeometryReader { space in
                HStack(spacing: 1) {
                    ForEach(Array(times.enumerated()), id: \.offset) { index, ms in
                        if ms > 0 { Rectangle().fill(Self.clocks[index].colour).frame(width: max(1.5, space.size.width * 0.8 * ms / longest)) }
                    }
                    if let waited = action.waitedMs, waited > 0 {
                        Rectangle().fill(Palette.star).frame(width: space.size.width * min(0.2, waited / longest))
                    }
                }
                .clipShape(.rect(cornerRadius: 2))
            }
            .frame(minWidth: 90, maxWidth: 220).frame(height: 8)
            .help(zip(Self.clocks, times).map { "\($0.name) \(Int($1)) ms" }.joined(separator: "  "))
            Text("\(total.formatted(.number.precision(.fractionLength(2)))) s").font(.mono(11.5, .semibold)).foregroundStyle(Palette.ink)
                .frame(width: 56, alignment: .trailing)
        }
        .padding(.vertical, 8)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(words)
        .accessibilityValue("\(isGood ? "Done" : "Failed"), \(Say.seconds(total))")
    }

    private func replay() {
        Task {
            await model.change("POST", "history/\(run.id)/replay",
                               done: "Sent to Nova as a dry run: nothing will be clicked or typed.")
        }
    }

    private func copy() {
        Task {
            guard let reply: ReplayReply = try? await model.api.get("history/\(run.id)") else { return }
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(reply.replay, forType: .string)
            model.show("Copied")
        }
    }
}
