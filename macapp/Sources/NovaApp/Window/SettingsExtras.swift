import SwiftUI

// The groups of the settings page that are not settings: permissions, startup, updates and health.

struct PermissionsGroup: View {
    let model: AppModel
    @ViewState private var reply: PermissionsReply?

    var body: some View {
        let rows = reply?.permissions ?? [], first = rows.first { !$0.ok }?.id
        TitledGroup(title: "Permissions",
                    remark: "Checked every two seconds. macOS asks Nova to restart after some of these change.") {
            ForEach(rows) { row in
                Row(title: row.name, help: row.ok ? "Allowed" : row.why, dot: row.ok ? Palette.ok : Palette.danger) {
                    if row.ok { Chip("On", .good) } else {
                        Button("Open System Settings") {
                            Task { await model.change("POST", "permissions/open", ["name": .string(row.name)]) }
                        }
                        .buttonStyle(.nova(row.id == first ? .primary : .plain))
                    }
                }
            }
        }
        .task {
            while !Task.isCancelled {
                if !model.isWindowClosed, let next: PermissionsReply = try? await model.api.get("permissions"), next != reply { reply = next }
                try? await Task.sleep(for: .seconds(2))
            }
        }
    }
}

struct StartupGroup: View {
    let model: AppModel
    @ViewState private var opensAtLogin = false

    var body: some View {
        TitledGroup(title: "Startup") {
            SavedToggle(label: "Open Nova at login",
                        help: "Starts listening when you log in. Turning this off does not stop Nova now.", value: opensAtLogin) { on in
                let reply = await model.change("PATCH", "login", ["enabled": .bool(on)], done: "Saved")
                opensAtLogin = reply?.enabled ?? opensAtLogin
                return reply?.ok == true
            }
        }
        .task {
            let login: LoginReply? = try? await model.api.get("login")
            opensAtLogin = login?.enabled ?? false
        }
    }
}

struct UpdatesGroup: View {
    let model: AppModel
    @ViewState private var update: UpdateReply?
    @ViewState private var isBusy = false
    @ViewState private var isGoingBack = false

    var body: some View {
        let back = update?.canRollback == true ? update?.previous : nil
        TitledGroup(title: "Updates") {
            Row(title: "Nova \(update?.version ?? "")",
                help: back.map { "You can go back to \($0)." }
                    ?? "Updates are signed; Nova checks the signature before installing.") {
                Button("Check for updates", action: check).buttonStyle(.nova).disabled(isBusy)
                if let back { Button("Go back to \(back)") { isGoingBack = true }.buttonStyle(.nova) }
            }
        }
        .confirmationDialog("Go back to Nova \(back ?? "")?", isPresented: $isGoingBack) {
            Button("Go Back") { Task { await model.change("POST", "update/rollback", done: "Done. Restart Nova.") } }
        }
        .task { update = try? await model.api.get("update") }
    }

    private func check() {
        isBusy = true
        Task {
            do {
                let reply: Reply = try await model.api.send("POST", "update/check", timeout: 60)
                if reply.available == true { model.show("Nova \(reply.version ?? "") is available.") }
                else { model.show(reply.error ?? "Nova is up to date.", isProblem: reply.error != nil) }
            } catch { model.show(error.localizedDescription, isProblem: true) }
            isBusy = false
        }
    }
}

struct HealthGroup: View {
    let model: AppModel
    let router: Router
    @ViewState private var isTesting = false

    var body: some View {
        TitledGroup(title: "Health") {
            Row(title: "Check Nova",
                help: "Permissions, the model, signed-in tools and Nova\u{2019}s own parts. Changes nothing.") {
                Button("Run check") {
                    router.sheet = SidePanel("Check Nova", detail: "Nothing is changed by this check.") { HealthSheet(model: model) }
                }
            }
            Row(title: "Self-test", help: "Proves this copy works in a throwaway folder, with no input and no change to your setup.") {
                Button(isTesting ? "Running\u{2026}" : "Run self-test", action: test).disabled(isTesting)
            }
            Row(title: "Model and tools", help: "The model Nova uses, its key, and the agent tools you are signed in to.") {
                Button("Show") { router.sheet = SidePanel("Model and tools") { LocalModelsSheet(model: model) } }
            }
            Row(title: "Change the model", help: "The models of the provider you use. Each pick is tried with one small request.") {
                Button("Choose") {
                    router.sheet = SidePanel("Change the model", detail: "Nova needs one that can use tools and see your screen.") {
                        ModelPicker(model: model)
                    }
                }
            }
        }
        .buttonStyle(.nova)
    }

    private func test() {
        isTesting = true
        Task {
            do {
                let reply: Reply = try await model.api.send("POST", "selftest", timeout: 200)
                let time = reply.seconds.map { " in \($0.formatted()) s" } ?? ""
                model.show(reply.ok == true ? "Self-test passed\(time)." : "Self-test failed: \(reply.error ?? "see the result file").",
                           isProblem: reply.ok != true)
            } catch { model.show(error.localizedDescription, isProblem: true) }
            isTesting = false
        }
    }
}

// MARK: What opens from the health rows

/// Reads something once and shows it, or says why not.
private struct SheetPage<Value: Decodable & Sendable, Content: View>: View {
    let model: AppModel
    let path: String
    let wait: String
    @ViewBuilder let content: (Value) -> Content
    @ViewState private var value: Value?
    @ViewState private var problem: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                if let value { content(value) } else {
                    HStack(spacing: 8) {
                        if problem == nil { ThinkingDots() }
                        Text(problem ?? wait).foregroundStyle(Palette.ink2)
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading).padding(EdgeInsets(top: 18, leading: 22, bottom: 28, trailing: 22))
        }
        .task {
            do { value = try await model.api.get(path, timeout: 60) } catch { problem = error.localizedDescription }
        }
    }
}

private struct HealthSheet: View {
    let model: AppModel

    var body: some View {
        SheetPage(model: model, path: "doctor", wait: "Checking") { (report: DoctorReply) in
            if report.fixes.isEmpty {
                Text("All good.").font(.body(13.5, .semibold)).foregroundStyle(Palette.ok)
            } else {
                TitledGroup(title: "To fix (\(report.fixes.count))") {
                    ForEach(Array(report.fixes.enumerated()), id: \.offset) { index, fix in
                        HStack(alignment: .firstTextBaseline, spacing: 10) {
                            Text("\(index + 1).").foregroundStyle(Palette.ink3).monospacedDigit()
                            Text(fix).lineSpacing(2.5).textSelection(.enabled)
                        }
                        .modifier(RowSpace())
                    }
                }
            }
            TitledGroup(title: "Nova\u{2019}s parts") {
                ForEach(Array(report.pieces.enumerated()), id: \.offset) { _, piece in
                    Row(title: piece.name, help: piece.detail ?? "") { Chip(piece.ok ? "OK" : "Problem", piece.ok ? .good : .late) }
                }
            }
            AgentRows(agents: report.agents ?? [])
        }
    }
}

private struct LocalModelsSheet: View {
    let model: AppModel

    var body: some View {
        SheetPage(model: model, path: "models", wait: "Looking") { (found: LocalModelsReply) in
            RowGroup {
                Row(title: found.model.provider, help: found.model.model.isEmpty ? "No model chosen" : found.model.model) {
                    Chip(!found.model.hasKey ? "No key" : found.model.key.isEmpty ? "No key needed" : "Key: \(found.model.key)",
                         found.model.hasKey ? .good : .late)
                }
            }
            AgentRows(agents: found.agents)
            Remark("Found by each tool\u{2019}s own status command. Nova never opens their files or reads their sign-in.")
        }
    }
}

private struct AgentRows: View {
    let agents: [LocalModelsReply.Agent]

    var body: some View {
        if !agents.isEmpty {
            TitledGroup(title: "Agent tools signed in on this Mac") {
                ForEach(agents) { agent in
                    Row(title: "\(agent.account) (\(agent.binary))", help: agent.route ?? "") { Text(agent.words) }
                }
            }
        }
    }
}

/// The models of the provider in use. A pick is tried with one tiny request and kept only when it works.
private struct ModelPicker: View {
    let model: AppModel
    @ViewState private var list: CatalogReply?
    @ViewState private var problem: String?
    @ViewState private var search = ""
    @ViewState private var current = ""
    @ViewState private var checking: String?

    var body: some View {
        VStack(spacing: 12) {
            NovaField(prompt: "Search models", text: $search)
            ScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    if let list {
                        let hits = found(list)
                        if hits.isEmpty { Remark(list.error == nil ? "No model matches." : "The model list could not be loaded.") } else {
                            RowGroup { ForEach(hits) { row($0) } }
                        }
                        let date = list.date ?? ""
                        Remark("\(list.name)\(date.isEmpty ? "" : ", list of \(date)"). Another provider: Run setup again.")
                    } else { Remark(problem ?? "Loading models\u{2026}") }
                }
                .padding(.horizontal, 4).padding(.bottom, 24)
            }
        }
        .padding(EdgeInsets(top: 16, leading: 18, bottom: 0, trailing: 18))
        .task {
            do {
                let reply: CatalogReply = try await model.api.send("POST", "setup/models", [:], timeout: 30)
                (list, current) = (reply, reply.inSettings ?? "")
            } catch { problem = error.localizedDescription }
        }
    }

    private func found(_ list: CatalogReply) -> [CatalogReply.Model] {
        let all = search.isEmpty ? list.models
            : list.models.filter { "\($0.name) \($0.maker) \($0.id) \($0.tag)".localizedStandardContains(search) }
        return Array(all.prefix(80))
    }

    private func row(_ item: CatalogReply.Model) -> some View {
        Row(title: item.name, help: [item.maker, item.tag, item.recommended ? "recommended" : ""].filter { !$0.isEmpty }.joined(separator: ", ")) {
            if item.id == current { Chip("In use", .good) } else {
                Button(checking == item.id ? "Checking\u{2026}" : "Use") { use(item) }.buttonStyle(.nova).disabled(checking != nil)
            }
        }
    }

    private func use(_ item: CatalogReply.Model) {
        guard let vendor = list?.vendor else { return }
        checking = item.id
        Task {
            do {
                let reply: ModelCheckReply = try await model.api.send("POST", "setup/model-check",
                                                                      ["model": .string(item.id), "vendor": .string(vendor), "save": "settings"], timeout: 60)
                if reply.ok {
                    current = item.id
                    model.show("Now using \(item.name).")
                } else {
                    let fix = reply.fix ?? ""
                    model.show("\(reply.title ?? "It did not work"). \(fix.isEmpty ? reply.detail ?? "" : fix)", isProblem: true)
                }
            } catch { model.show(error.localizedDescription, isProblem: true) }
            checking = nil
        }
    }
}
