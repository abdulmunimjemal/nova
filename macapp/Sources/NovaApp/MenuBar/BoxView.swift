import SwiftUI

/// Under the menu bar icon: type a request, see what Nova is doing, stop it, and the last few tasks.
struct BoxView: View {
    let model: AppModel
    var showMeeting: () -> Void = {}
    let open: (Page?) -> Void
    let quit: () -> Void
    let close: () -> Void
    @ViewState private var live: LiveReply?
    @ViewState private var text = ""
    @ViewState private var note: AppModel.Flash?
    @ViewState private var isInstalling = false
    @ViewState private var isRetrying = false
    @FocusState private var isFocused: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header
            if let problem { problemCard(problem) }
            if let offer = live?.offer { offerCard(offer.note) }
            MeetingRow(meeting: model.meeting, show: showMeeting)
            askRow
            hint
            if let update = live?.update { updateRow(update) }
            if let task = live?.task { section("Now") { NowView(task: task) { stop() } } }
            section("Recent", link: "See all") { recent }
            footer
        }
        .frame(width: 360)
        .novaGlass(.rect(cornerRadius: 20, style: .continuous), strength: 0.82)
        .foregroundStyle(Palette.ink)
        .tint(Palette.accent)
        .overlay(alignment: .bottom) { ToastView(flash: $note).padding(.bottom, 12) }
        .onAppear { isFocused = true }
        .onExitCommand(perform: close)
        .task {
            while !Task.isCancelled {
                await refresh()
                try? await Task.sleep(for: .milliseconds(live?.task == nil ? 900 : 300))
            }
        }
    }

    private func refresh() async {
        do { live = try await model.api.get("live") } catch { if model.link == .offline { live = nil } }
    }

    private var isRunning: Bool { live?.running ?? model.isOnline }
    private var isListening: Bool { live?.listening ?? (model.listening != .paused) }
    private var mood: Mood { live.flatMap { Mood(rawValue: $0.state) } ?? model.moment.mood }
    private var isTalking: Bool {
        isRunning && isListening && (live?.awake == true || mood == .listening || mood == .waking)
    }
    private var problem: String? {
        if !isRunning { return live == nil && model.link == .connecting ? nil : "Nova is not running. Start it with: nova start" }
        return live?.problems.first.map { $0.hasSuffix(".") ? $0 : $0 + "." }
    }

    // MARK: The head

    private var header: some View {
        HStack(spacing: 8) {
            SparkMark().frame(width: 16, height: 16).foregroundStyle(Palette.accent)
            Text("Nova").font(.round(14, .semibold))
            Spacer()
            status
            IconButton("Settings", .settings, size: 28) { open(.settings) }
        }
        .padding(EdgeInsets(top: 12, leading: 14, bottom: 10, trailing: 10))
    }

    private var status: some View {
        let (word, colour): (String, Color) =
            !isRunning ? ("Not running", Palette.danger)
            : !isListening ? ("Paused", Palette.star)
            : mood.isLive ? (Moment(mood: mood).word, Palette.accent)
            : mood == .error || problem != nil ? ("Problem", Palette.danger) : ("Ready", Palette.ok)
        return HStack(spacing: 5) {
            Dot(colour: colour, size: 6).modifier(Pulse(isOn: isRunning && isListening && mood.isLive))
            Text(word).font(.body(11.5)).foregroundStyle(Palette.ink2)
        }
        .accessibilityElement(children: .combine)
    }

    private func problemCard(_ words: String) -> some View {
        HStack(alignment: .top, spacing: 8) {
            IconView(.warn, size: 12).foregroundStyle(Palette.danger).padding(.top, 2)
            Text(isRetrying ? "Checking again..." : words).font(.body(12.5)).foregroundStyle(Palette.ink2)
                .textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
            Button("Retry") {
                isRetrying = true
                model.retry()
                Task { try? await Task.sleep(for: .milliseconds(1200)); await refresh(); isRetrying = false }
            }
            .buttonStyle(LinkButton())
        }
        .modifier(BoxCard())
    }

    private func offerCard(_ words: String) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .top, spacing: 8) {
                IconView(.warn, size: 12).foregroundStyle(Palette.star).padding(.top, 2)
                Text(words).font(.body(12.5)).fixedSize(horizontal: false, vertical: true)
            }
            HStack(spacing: 12) {
                Button("Set up a model") { open(.settings) }.buttonStyle(.nova(.primary, isSmall: true))
                Button("Other models") { open(.settings) }.buttonStyle(LinkButton())
            }
        }
        .modifier(BoxCard(ring: Palette.star.opacity(0.55)))
    }

    // MARK: Asking

    private var askRow: some View {
        HStack(spacing: 8) {
            Button { model.talk(!isTalking) } label: {
                IconView(.mic, size: 14)
                    .foregroundStyle(isTalking ? Palette.onAccent : Palette.accent)
                    .frame(width: 28, height: 28)
                    .background { Circle().fill(isTalking ? Palette.accent : .clear).strokeBorder(Palette.accent, lineWidth: 1.2) }
                    .contentShape(.circle)
            }
            .buttonStyle(.plain)
            .help("Talk: or say Hey Nova")
            .accessibilityLabel(isTalking ? "Stop listening" : "Talk")
            let prompt = isRunning ? "Ask Nova to do something" : "Nova is not running"
            TextField(prompt, text: $text, prompt: Text(prompt).foregroundStyle(Palette.ink3))
                .textFieldStyle(.plain).font(.body(13.5)).focused($isFocused).onSubmit(send)
        }
        .padding(.leading, 6).padding(.trailing, 8)
        .frame(height: 40)
        .fieldFace(isFocused: isFocused, radius: 9, fill: Palette.surface.opacity(0.75))
        .padding(.horizontal, 14)
        .disabled(!isRunning)
    }

    /// The old box ended this line with "Say it in your own words", which never fitted beside the talk key.
    private var hint: some View {
        let wake = live?.hints?.wake ?? "Hey Nova"
        let key = live?.hints?.talk ?? ""
        return Text(key.isEmpty ? "Say **\(wake)** from any app"
                    : live?.hints?.talkSolo == true ? "Hold **\(key)** to talk, tap it to listen to everything, or say **\(wake)**"
                    : "Hold **\(key)** or say **\(wake)**")
            .font(.body(11.5)).foregroundStyle(Palette.ink2)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, 14).padding(.top, 6)
    }

    private func send() {
        let request = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !request.isEmpty else { return }
        Task {
            let problem = await model.ask(request)
            if problem == nil { text = "" }
            note = .init(text: problem ?? "Sent to Nova", isProblem: problem != nil)
        }
    }

    private func stop() {
        model.stop()
        note = .init(text: "Stopped")
    }

    private func updateRow(_ update: LiveReply.Update) -> some View {
        HStack(spacing: 6) {
            IconView(.down, size: 12).foregroundStyle(Palette.accent)
            Text(isInstalling ? "Installing the update..." : "Nova \(update.version) is ready to install.")
                .frame(maxWidth: .infinity, alignment: .leading)
            if !isInstalling {
                Button("Install", action: install)
                Button("Later") { Task { await model.change("POST", "update/dismiss") } }
            }
        }
        .buttonStyle(LinkButton(size: 11.5))
        .font(.body(11.5)).foregroundStyle(Palette.ink2)
        .padding(.horizontal, 14).padding(.top, 8)
    }

    private func install() {
        isInstalling = true
        Task {
            let reply: Reply? = try? await model.api.send("POST", "update/install", timeout: 300)
            let isDone = reply?.ok == true
            note = .init(text: reply?.message ?? reply?.error ?? (isDone ? "Installed." : "The update did not install."),
                         isProblem: !isDone)
            isInstalling = false
        }
    }

    // MARK: Lists

    private func section(_ title: String, link: String? = nil, @ViewBuilder content: () -> some View) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text(title.uppercased()).font(.body(11, .semibold)).kerning(0.5).foregroundStyle(Palette.ink3)
                    .accessibilityLabel(title).accessibilityAddTraits(.isHeader)
                Spacer()
                if let link { Button(link) { open(.history) }.buttonStyle(LinkButton()) }
            }
            content()
        }
        .padding(EdgeInsets(top: 12, leading: 14, bottom: 4, trailing: 14))
        .overlay(alignment: .top) { Hairline() }
        .padding(.top, 12)
    }

    @ViewBuilder private var recent: some View {
        let runs = live?.recent ?? []
        if runs.isEmpty {
            Text("Nothing yet. Ask for something above.").font(.body(12.5)).foregroundStyle(Palette.ink2).frame(height: 26)
        } else {
            VStack(spacing: 0) {
                ForEach(runs) { run in
                    HStack(spacing: 8) {
                        StepMark(state: run.state ?? "done")
                        Text(run.title ?? "").font(.body(12.5)).lineLimit(1).help(run.title ?? "")
                            .frame(maxWidth: .infinity, alignment: .leading)
                        Text(run.duration.map(Say.seconds) ?? "").font(.mono(11.5)).foregroundStyle(Palette.ink2)
                        Text(run.started.map { Say.shortAgo($0) } ?? "").font(.body(11)).foregroundStyle(Palette.ink3)
                            .frame(width: 38, alignment: .trailing)
                    }
                    .frame(height: 26)
                    .accessibilityElement(children: .combine)
                }
            }
        }
    }

    private var footer: some View {
        HStack(spacing: 14) {
            Button("History") { open(.history) }
            Button("Settings") { open(.settings) }
            Spacer()
            Button("Quit", action: quit)
        }
        .buttonStyle(LinkButton())
        .padding(.horizontal, 14).padding(.vertical, 9)
        .overlay(alignment: .top) { Hairline() }
        .padding(.top, 10)
    }
}

private struct BoxCard: ViewModifier {
    var ring: Color?

    func body(content: Content) -> some View {
        content
            .padding(10).frame(maxWidth: .infinity, alignment: .leading)
            .background(Palette.surface.opacity(0.6), in: .rect(cornerRadius: 10))
            .overlay { if let ring { RoundedRectangle(cornerRadius: 10).strokeBorder(ring, lineWidth: 1) } }
            .padding(.horizontal, 14).padding(.bottom, 10)
    }
}

/// Nova's two sparkles, as on the menu bar icon.
struct SparkMark: View {
    var body: some View {
        ZStack {
            Drawn("M8 1.5c.6 3.6 1.6 4.6 6.9 6.9-5.3 2.3-6.3 3.3-6.9 6.9C7.4 11.7 6.4 10.7 1.1 8.4 6.4 6.1 7.4 5.1 8 1.5Z", box: 18).fill()
            Drawn("M14.3 11.7c.3 1.5.6 1.8 2.9 2.9-2.3 1.1-2.6 1.4-2.9 2.9-.3-1.5-.6-1.8-2.9-2.9 2.3-1.1 2.6-1.4 2.9-2.9Z", box: 18)
                .fill().opacity(0.7)
        }
        .accessibilityHidden(true)
    }
}

/// Breathes while something is going on.
struct Pulse: ViewModifier {
    let isOn: Bool
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @ViewState private var isLow = false

    func body(content: Content) -> some View {
        content.opacity(isLow ? 0.35 : 1).task(id: isOn && !reduceMotion) {
            if isOn, !reduceMotion { withAnimation(.easeInOut(duration: 0.65).repeatForever()) { isLow = true } }
            else { withAnimation(.easeOut(duration: 0.1)) { isLow = false } }
        }
    }
}

/// The task under way: its steps on a rail.
struct NowView: View {
    let task: LiveTask
    let stop: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Text(task.title).font(.body(13, .semibold)).lineLimit(1).help(task.title)
                    .frame(maxWidth: .infinity, alignment: .leading)
                Text(Say.clock(seconds: task.elapsed ?? 0)).font(.mono(11.5)).foregroundStyle(Palette.ink2)
                Button(action: stop) {
                    HStack(spacing: 5) {
                        RoundedRectangle(cornerRadius: 1.5).fill(Palette.danger).frame(width: 7, height: 7)
                        Text("Stop").font(.body(12, .medium))
                    }
                    .padding(.horizontal, 8).frame(height: 22)
                    .background { Capsule().fill(Palette.surface).strokeBorder(Palette.line2, lineWidth: 0.5) }
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Stop task")
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    if task.steps.isEmpty { row(Step(text: "Thinking", status: "active")) }
                    ForEach(Array(task.steps.enumerated()), id: \.offset) { row($1) }
                }
                .background(alignment: .leading) {
                    Rectangle().fill(Palette.line2).frame(width: 1).padding(.vertical, 10).padding(.leading, 7.5)
                }
            }
            .defaultScrollAnchor(.bottom)
            .frame(height: min(168, CGFloat(max(1, task.steps.count)) * 24))
            .scrollBounceBehavior(.basedOnSize)
        }
        .padding(10)
        .background(Palette.surface.opacity(0.6), in: .rect(cornerRadius: 10))
    }

    private func row(_ step: Step) -> some View {
        let isNow = step.status == "active" || step.status == "waiting"
        return HStack(spacing: 8) {
            StepMark(state: step.status)
            Text(step.text).font(.body(12.5, isNow ? .semibold : .regular)).lineLimit(1).help(step.text)
                .foregroundStyle(step.status == "todo" ? Palette.ink3 : Palette.ink)
                .frame(maxWidth: .infinity, alignment: .leading)
            if step.status == "waiting" { Text("waiting for your yes").font(.body(11.5, .medium)).foregroundStyle(Palette.starInk) }
            else if let ms = step.ms, ms > 0 { Text(Say.seconds(ms / 1000)).font(.mono(11.5)).foregroundStyle(Palette.ink3) }
        }
        .frame(height: 24)
        .accessibilityElement(children: .combine)
    }
}

/// How a step or a task stands: a small round mark.
struct StepMark: View {
    let state: String

    var body: some View {
        ZStack {
            Circle().fill(Palette.fill2)
            switch state {
            case "done": IconView(.check, size: 10).foregroundStyle(Palette.ok)
            case "active": Dot(colour: Palette.accent, size: 6).modifier(Pulse(isOn: true))
            case "waiting": Dot(colour: Palette.star, size: 6)
            case "todo": Circle().strokeBorder(Palette.ink3, lineWidth: 1.2).frame(width: 7, height: 7)
            default: IconView(.close, size: 10).foregroundStyle(Palette.danger)
            }
        }
        .frame(width: 16, height: 16)
        .accessibilityElement()
        .accessibilityLabel(["done": "Done", "active": "Running", "waiting": "Waiting for you", "todo": "To do",
                             "stopped": "Stopped"][state] ?? "Failed")
    }
}

/// The call going on now: help can still be started here after the offer has left the screen.
private struct MeetingRow: View {
    let meeting: MeetingModel
    let show: () -> Void

    var body: some View {
        if meeting.phase == .offered {
            VStack(alignment: .leading, spacing: 9) {
                name(detail: "Nova can help in this call.")
                HStack(spacing: 6) {
                    Button("Help me") { meeting.command(.start) }.buttonStyle(.nova(.primary, isSmall: true))
                    Button("Notes only") { meeting.command(.notesOnly) }.buttonStyle(.nova(.plain, isSmall: true))
                }
            }
            .modifier(BoxCard())
        } else if meeting.isOn {
            HStack {
                name(detail: meeting.phase == .paused ? "Paused" : meeting.phase == .ending ? "The call has ended" : "Helping")
                Spacer()
                Button("Show", action: show).buttonStyle(.nova(.plain, isSmall: true))
            }
            .modifier(BoxCard())
        }
    }

    private func name(detail: String) -> some View {
        HStack(spacing: 9) {
            IconView(.meetings, size: 16).foregroundStyle(Palette.accent)
            VStack(alignment: .leading, spacing: 1) {
                Text(meeting.meeting?.name ?? "Meeting").font(.body(13, .semibold)).lineLimit(1)
                Text(detail).font(.body(12)).foregroundStyle(Palette.ink2)
            }
        }
    }
}
