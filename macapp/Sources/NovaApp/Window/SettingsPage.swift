import SwiftUI

/// Everything Nova can be told, on one page, with one search over all of it. The list comes from the engine, so a new
/// setting shows up here by itself.
struct SettingsPage: View {
    let model: AppModel
    let router: Router
    let openSetup: () -> Void
    @ViewState private var search = ""

    struct Everything: Sendable { var prefs: Prefs; var microphones: [String] }

    var body: some View {
        let search = search.trimmingCharacters(in: .whitespaces)
        return Loading(model: model, areas: ["settings"]) { api in
            async let prefs: Prefs = api.get("prefs")
            async let mics: MicrophonesReply? = try? api.get("microphones")
            return Everything(prefs: try await prefs, microphones: await mics?.microphones.map(\.name) ?? [])
        } content: { all in
            SettingsList(model: model, router: router, all: all, search: search, openSetup: openSetup)
        }
        .search($search, "Search settings")
    }
}

private struct SettingsList: View {
    let model: AppModel
    let router: Router
    let all: SettingsPage.Everything
    let search: String
    let openSetup: () -> Void
    @ViewState private var showsAdvanced = false
    @ViewState private var place = ScrollPosition()

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 26) {
                PageHead(title: "Settings", about: "Everything Nova can be told, in one place. Changes save right away; you "
                         + "can also say them.") {
                    Button("Run setup again", action: openSetup).buttonStyle(.nova)
                }
                if search.isEmpty {
                    if all.prefs.sample { Remark("Sample settings: changes here do not reach Nova.").padding(.vertical, -10) }
                    PermissionsGroup(model: model).id("permissions")
                    StartupGroup(model: model).id("app")
                    ForEach(groups) { group($0).id($0.id) }
                    UpdatesGroup(model: model)
                    HealthGroup(model: model, router: router).id("health")
                } else {
                    let hits = groups.compactMap(found)
                    if hits.isEmpty { EmptyPage("No setting matches \u{201C}\(search)\u{201D}.") }
                    ForEach(hits) { hit in TitledGroup(title: hit.title) { rows(hit.items) } }
                }
            }
            .scrollTargetLayout()
            .padding(EdgeInsets(top: 8, leading: pageGap(router.pageWidth), bottom: 64, trailing: pageGap(router.pageWidth)))
            .frame(maxWidth: Page.settings.column).frame(maxWidth: .infinity)
        }
        .scrollPosition($place)
        .onAppear(perform: goToDetail)
        .onChange(of: router.detail, goToDetail)
    }

    private func goToDetail() {
        guard let id = router.takeDetail() else { return }
        showsAdvanced = showsAdvanced || id == "advanced"
        place.scrollTo(id: id, anchor: .top)
    }

    /// The engine's groups in its order, with everything about meetings in one group of its own.
    private var groups: [Prefs.Group] {
        let meetings = MeetingSettings.items(all.prefs)
        var out = all.prefs.groups.filter { $0.id != "meetings" }.map { group in
            var group = group
            group.items.removeAll { item in meetings.contains { $0.key == item.key } }
            return group
        }
        if !meetings.isEmpty {
            let at = out.firstIndex { $0.id == "accounts" } ?? out.endIndex
            out.insert(Prefs.Group(id: "meetings", title: "Meetings", about: "", items: meetings), at: at)
        }
        return out.filter { !$0.items.isEmpty }
    }

    private func found(_ group: Prefs.Group) -> Prefs.Group? {
        var group = group
        group.items = group.items.filter { $0.matches(search) }
        return group.items.isEmpty ? nil : group
    }

    @ViewBuilder private func group(_ group: Prefs.Group) -> some View {
        switch group.id {
        case "meetings": MeetingSettings(model: model, items: group.items, microphones: all.microphones)
        case "advanced" where !showsAdvanced:
            TitledGroup(title: group.title) {
                Row(title: "More settings", help: "For when you want to change how a part of Nova works.") {
                    Button("Show all \(group.items.count)") { showsAdvanced = true }.buttonStyle(.nova)
                }
            }
        default: TitledGroup(title: group.title) { rows(group.items) }
        }
    }

    private func rows(_ items: [Prefs.Item]) -> some View {
        ForEach(items) { PrefRow(model: model, item: $0, microphones: all.microphones) }
    }
}

/// One setting, with the control its kind asks for.
struct PrefRow: View {
    let model: AppModel
    let item: Prefs.Item
    let microphones: [String]

    var body: some View {
        switch item.kind {
        case "switch":
            SavedToggle(label: item.title, help: item.explanation, value: item.value.bool ?? false) { await save(.bool($0)) }
        case "textarea":
            VStack(alignment: .leading, spacing: 10) {
                RowLabel(title: item.title, help: item.explanation)
                SavedText(label: item.title, value: item.value.text, isLong: true) { put(.string($0)) }
            }
            .modifier(RowSpace())
        default:
            Row(title: item.title, help: item.explanation) { control }
        }
    }

    @ViewBuilder private var control: some View {
        switch item.kind {
        case "colour":
            ColourChoice(swatches: item.swatches ?? [], value: item.value.string ?? "", label: item.title) { put(.string($0)) }
        case "select":
            picker((item.choices ?? []).map { ($0, Prefs.Item.word($0)) })
        case "microphone":
            picker([("", "System default")] + microphones.map { ($0, $0) })
        case "slider":
            Text("Careful").font(.body(11.5)).foregroundStyle(Palette.ink3)
            Slider(value: Binding(get: { item.value.number ?? 0 }, set: { put(.number($0)) }),
                   in: (item.min ?? 0)...(item.max ?? 1), step: item.step ?? 0.5) { Text(item.title) }
                .labelsHidden().frame(width: 150)
            Text("Fast").font(.body(11.5)).foregroundStyle(Palette.ink3)
        case "number":
            NumberField(item: item, save: put)
        case "time":
            TimeField(label: item.title, value: item.value.string ?? "") { put(.string($0)) }
        case "timerange":
            let times = item.value.strings ?? []
            if times.count == 2 {
                TimeRange(label: item.title, from: times[0], to: times[1]) { put(.array([.string($0), .string($1)])) }
            }
        case "list":
            SavedText(label: item.title, value: item.value.text) { text in
                let parts = text.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }
                put(.array(parts.filter { !$0.isEmpty }.map(JSONValue.string)))
            }
        case "shortcut":
            ShortcutRecorder(item: item, save: { put(["js": $0]) })
        default:
            SavedText(label: item.title, value: item.value.text) { put(.string($0)) }
        }
    }

    private func picker(_ choices: [(String, String)]) -> some View {
        let value = item.value.string ?? ""
        let all = choices.contains { $0.0 == value } ? choices : choices + [(value, Prefs.Item.word(value))]
        return Choice(label: item.title, options: all, value: value) { put(.string($0)) }
    }

    private func put(_ value: JSONValue) { Task { await save(value) } }

    @discardableResult
    private func save(_ value: JSONValue) async -> Bool {
        await model.change("PATCH", "prefs", ["set": .object([item.key: value])], done: "Saved")?.ok == true
    }
}

/// The named colours as dots, and the system's picker for any other.
private struct ColourChoice: View {
    let swatches: [Prefs.Swatch]
    let value: String
    let label: String
    let save: (String) -> Void
    @ViewState private var own = Color.clear
    @ViewState private var waiting: Task<Void, Never>?

    var body: some View {
        HStack(spacing: 8) {
            ForEach(swatches) { swatch in
                Button { save(swatch.id) } label: {
                    Circle().fill(Self.colour(swatch.hex)).frame(width: 18, height: 18)
                        .padding(3)
                        .overlay { Circle().stroke(Self.colour(swatch.hex), lineWidth: 2).opacity(value == swatch.id ? 1 : 0) }
                }
                .buttonStyle(.plain)
                .help(swatch.name)
                .accessibilityLabel(swatch.name)
                .accessibilityAddTraits(value == swatch.id ? .isSelected : [])
            }
            ColorPicker(label, selection: Binding(get: { own }, set: pick), supportsOpacity: false).labelsHidden()
        }
        .onAppear(perform: show)
        .onChange(of: value, show)
    }

    private func show() { own = Self.colour(swatches.first { $0.id == value }?.hex ?? value) }

    /// The picker reports every move; the colour is saved once it rests.
    private func pick(_ colour: Color) {
        own = colour
        waiting?.cancel()
        waiting = Task {
            try? await Task.sleep(for: .milliseconds(300))
            guard !Task.isCancelled, let rgb = NSColor(colour).usingColorSpace(.sRGB) else { return }
            save(String(format: "#%02x%02x%02x", Int((rgb.redComponent * 255).rounded()),
                        Int((rgb.greenComponent * 255).rounded()), Int((rgb.blueComponent * 255).rounded())))
        }
    }

    private static func colour(_ hex: String) -> Color {
        let rgb = RGB(Int(hex.dropFirst(), radix: 16) ?? 0)
        return Color(red: rgb.r, green: rgb.g, blue: rgb.b)
    }
}

private struct NumberField: View {
    let item: Prefs.Item
    let save: (JSONValue) -> Void
    @ViewState private var number = 0.0
    @FocusState private var isFocused: Bool

    var body: some View {
        HStack(spacing: 6) {
            TextField(item.title, value: $number, format: .number.grouping(.never).precision(.fractionLength(0...4)))
                .textFieldStyle(.plain).labelsHidden().multilineTextAlignment(.trailing).monospacedDigit()
                .foregroundStyle(Palette.ink)
                .padding(.horizontal, 10).frame(width: 84, height: 27).fieldFace(isFocused: isFocused)
                .focused($isFocused).onSubmit(commit)
            Stepper(item.title, value: Binding(get: { number }, set: { number = $0; commit() }),
                    in: (item.min ?? -.greatestFiniteMagnitude)...(item.max ?? .greatestFiniteMagnitude),
                    step: item.step ?? ((item.value.number ?? 0).rounded() == item.value.number ? 1 : 0.1))
                .labelsHidden()
        }
        .onAppear { number = item.value.number ?? 0 }
        .onChange(of: item.value) { if !isFocused { number = item.value.number ?? 0 } }
        .onChange(of: isFocused) { if !isFocused { commit() } }
    }

    private func commit() {
        if let low = item.min { number = max(low, number) }
        if let high = item.max { number = min(high, number) }
        if number != item.value.number { save(.number(number)) }
    }
}
