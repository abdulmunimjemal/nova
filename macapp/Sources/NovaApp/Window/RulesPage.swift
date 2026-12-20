import SwiftUI

struct RulesPage: View {
    let model: AppModel

    var body: some View {
        Loading(model: model, areas: ["settings"]) { api in
            try await api.get("settings") as Schedule
        } content: { RulesForm(model: model, plan: $0) }
    }
}

private struct RulesForm: View {
    let model: AppModel
    let plan: Schedule
    @ViewState private var newRule = ""

    var body: some View {
        PageScroll(page: .rules) { _ in
            PageHead(title: "Rules and schedule",
                     about: "When Nova checks in, when it stays quiet, and the rules it follows. Changes save right away.")
            brief
            quiet
            checks
            accounts
            if let policy = plan.speakPolicy {
                TitledGroup(title: "When Nova speaks up") {
                    VStack(alignment: .leading, spacing: 10) {
                        Text("Describe in your own words when Nova may talk out loud without being asked.")
                            .font(.body(12)).foregroundStyle(Palette.ink3)
                        SavedText(label: "When Nova speaks up", value: policy, isLong: true, allowsEmpty: false) {
                            set(["speak_policy": .string($0)])
                        }
                    }
                    .modifier(RowSpace())
                }
            }
            rules
            HStack(spacing: 10) {
                IconView(.mic, size: 16).foregroundStyle(Palette.accentInk)
                Text("You can also just say it: \(Text("\u{201C}Hey Nova, move my brief to 9 and keep weekends quiet.\u{201D}").fontWeight(.medium).foregroundStyle(Palette.ink))")
                    .foregroundStyle(Palette.ink2)
            }
            .padding(.horizontal, 16).padding(.vertical, 14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Palette.accentSoft, in: .rect(cornerRadius: 12, style: .continuous))
            changes
        }
    }

    private var brief: some View {
        TitledGroup(title: "Morning brief") {
            if let on = plan.briefEnabled {
                toggle("Give me a morning brief", "brief_enabled", on,
                       help: "Your day in under a minute: calendar, mail that matters, and what is waiting on you.")
            }
            if plan.briefEnabled != false, let time = plan.briefTime {
                Row(title: "Brief time", help: plan.briefRule.map(Say.sentences) ?? "Nova gives the brief at this time if you "
                    + "are at the laptop, or the first time you use it after that.") {
                    TimeField(label: "Brief time", value: time) { set(["brief_time": .string($0)]) }
                }
            }
        }
    }

    private var quiet: some View {
        TitledGroup(title: "Quiet hours") {
            if let start = plan.quietStart, let end = plan.quietEnd {
                Row(title: "Stay quiet", help: "No speech and no notifications during these hours.") {
                    TimeRange(label: "Quiet", from: start, to: end) { from, to in
                        set(["quiet_start": .string(from), "quiet_end": .string(to)])
                    }
                }
            }
            if let on = plan.urgentInQuiet {
                toggle("Let urgent alerts through", "urgent_in_quiet", on,
                       help: "Something truly urgent can still reach you in quiet hours.")
            }
        }
    }

    private var checks: some View {
        TitledGroup(title: "Checking your accounts",
                    remark: "Each check is a small model request on your key. Most checks end quietly.") {
            if let on = plan.checksEnabled {
                toggle("Check my accounts", "checks_enabled", on,
                       help: "Nova looks for new mail, calendar changes and messages, and only speaks up when something matters.")
            }
            if plan.checksEnabled != false {
                if let every = plan.busyEvery {
                    Row(title: "During busy hours", help: busyHours) { interval("During busy hours", "busy_every", every) }
                }
                if let start = plan.busyStart, let end = plan.busyEnd {
                    Row(title: "Busy hours") {
                        TimeRange(label: "Busy hours", from: start, to: end) { from, to in
                            set(["busy_start": .string(from), "busy_end": .string(to)])
                        }
                    }
                }
                if let days = plan.busyDays { Row(title: "Busy days") { DayPicker(days: days) { set(["busy_days": $0]) } } }
                if let every = plan.otherEvery {
                    Row(title: "Other times", help: "Evenings, nights and weekends.") { interval("Other times", "other_every", every) }
                }
            }
        }
    }

    private var busyHours: String {
        let hours = [plan.busyStart, plan.busyEnd].compactMap { $0.flatMap(Say.clock(_:)) }
            .map { $0.formatted(date: .omitted, time: .shortened) }
        return "\(Say.days(plan.busyDays ?? [])), \(hours.joined(separator: " to "))"
    }

    @ViewBuilder private var accounts: some View {
        let known = plan.accounts.filter { $0.enabled != nil }
        if !known.isEmpty {
            TitledGroup(title: "Accounts Nova watches") {
                ForEach(known) { toggle($0.label, $0.key, $0.enabled ?? false, help: $0.what) }
            }
        }
    }

    private var rules: some View {
        TitledGroup(title: "Your rules") {
            let all = plan.rules ?? []
            if all.isEmpty {
                Text("No rules yet. Rules are plain sentences Nova follows when it decides whether to bother you.")
                    .font(.body(13)).foregroundStyle(Palette.ink3).multilineTextAlignment(.center)
                    .frame(maxWidth: .infinity).padding(.horizontal, 16).padding(.vertical, 22)
            }
            ForEach(all, id: \.self) { rule in
                RuleRow(rule: rule) { patch(["remove_rule": .string(rule)], done: "Rule removed") }
            }
            HStack(spacing: 8) {
                NovaField(prompt: "Add a rule, for example: Never bother me about newsletters", text: $newRule, submit: addRule)
                Button("Add", action: addRule).buttonStyle(.nova)
            }
            .padding(.horizontal, 12).padding(.vertical, 10)
        }
    }

    @ViewBuilder private var changes: some View {
        if !plan.changes.isEmpty {
            TitledGroup(title: "Recent changes") {
                ForEach(Array(plan.changes.prefix(6).enumerated()), id: \.offset) { _, change in
                    HStack(alignment: .firstTextBaseline, spacing: 16) {
                        Text(Say.ago(change.ts)).font(.body(12)).foregroundStyle(Palette.ink3).frame(width: 110, alignment: .leading)
                        Text(change.text).frame(maxWidth: .infinity, alignment: .leading)
                        Text(change.by).font(.body(12)).foregroundStyle(Palette.ink3)
                    }
                    .modifier(RowSpace())
                    .accessibilityElement(children: .combine)
                }
            }
        }
    }

    private func toggle(_ label: String, _ key: String, _ value: Bool, help: String = "") -> some View {
        SavedToggle(label: label, help: help, value: value) { on in
            await model.change("PATCH", "settings", ["set": .object([key: .bool(on)])],
                               done: on ? "Turned on" : "Turned off")?.ok == true
        }
    }

    private func interval(_ label: String, _ key: String, _ value: Int) -> some View {
        let choices = Set([10, 15, 20, 30, 45, 60, 90, 120, 180, 240, 360, value]).sorted()
        return Choice(label: label, options: choices.map { ($0, Say.every($0)) }, value: value) {
            set(.object([key: .number(Double($0))]))
        }
    }

    private func set(_ changes: JSONValue) { patch(["set": changes], done: "Saved") }
    private func patch(_ body: JSONValue, done: String) { Task { await model.change("PATCH", "settings", body, done: done) } }

    private func addRule() {
        let rule = newRule.trimmingCharacters(in: .whitespaces)
        guard !rule.isEmpty else { return }
        Task {
            if await model.change("PATCH", "settings", ["add_rule": .string(rule)], done: "Rule added")?.ok == true { newRule = "" }
        }
    }
}

private struct RuleRow: View {
    let rule: String
    let remove: () -> Void
    @ViewState private var isHovered = false

    var body: some View {
        HStack(alignment: .center, spacing: 10) {
            Text("\u{201C}").font(.round(18, .bold)).foregroundStyle(Palette.accent).frame(height: 12, alignment: .top)
                .accessibilityHidden(true)
            Text(rule).font(.body(14)).lineSpacing(3).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
            IconButton("Remove this rule", .close, size: 24, action: remove).opacity(isHovered ? 1 : 0.45)
        }
        .modifier(RowSpace())
        .contentShape(.rect)
        .onHover { isHovered = $0 }
        .contextMenu { Button("Remove Rule", role: .destructive, action: remove) }
    }
}

private struct DayPicker: View {
    let days: [String]
    let save: (JSONValue) -> Void

    var body: some View {
        let chosen = Set(days.map { String($0.prefix(3)) })
        HStack(spacing: 4) {
            ForEach(Say.weekdays, id: \.self) { day in
                let isOn = chosen.contains(day)
                Button {
                    let next = isOn ? chosen.subtracting([day]) : chosen.union([day])
                    if !next.isEmpty { save(.array(Say.weekdays.filter(next.contains).map(JSONValue.string))) }
                } label: {
                    Text(day.prefix(2)).font(.body(11.5, .semibold))
                        .foregroundStyle(isOn ? Palette.accentInk : Palette.ink3)
                        .frame(width: 30, height: 26)
                        .background(isOn ? Palette.accentSoft2 : .clear, in: .rect(cornerRadius: 7, style: .continuous))
                        .overlay { RoundedRectangle(cornerRadius: 7, style: .continuous).strokeBorder(Palette.line2, lineWidth: isOn ? 0 : 0.5) }
                        .contentShape(.rect)
                }
                .buttonStyle(.plain)
                .accessibilityLabel(day)
                .accessibilityAddTraits(isOn ? .isSelected : [])
            }
        }
    }
}
