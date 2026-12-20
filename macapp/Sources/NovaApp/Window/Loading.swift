import SwiftUI

/// Loads a page's data, shows it, and reloads it when the engine says its areas changed. The last good data
/// stays on screen while a reload runs, and while Nova is away.
struct Loading<Value: Sendable, Content: View>: View {
    let model: AppModel
    let areas: [String]
    /// Load again when this changes (a search, a longer list).
    var key: String = ""
    let load: @Sendable (API) async throws -> Value
    @ViewBuilder let content: (Value) -> Content

    @ViewState private var value: Value?
    @ViewState private var problem: String?
    @ViewState private var retries = 0

    var body: some View {
        Group {
            if let value {
                content(value).safeAreaInset(edge: .top, spacing: 0) { if model.link == .offline { OfflineBar() } }
            } else if model.link == .offline {
                OfflineView()
            } else if let problem {
                VStack(spacing: 14) {
                    EmptyPage("This could not be loaded. \(problem)").frame(height: 200)
                    Button("Try again") { retries += 1 }.buttonStyle(.nova)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                Color.clear.accessibilityLabel("Loading")        // there before the eye would see a spinner
            }
        }
        .task(id: "\(model.revision(of: areas)) \(key) \(retries)") {
            guard model.link != .offline else { return }
            do {
                value = try await load(model.api)
                problem = nil
                model.hasLoadedPage = true
            } catch is CancellationError {
            } catch APIError.offline {
            } catch {
                problem = error.localizedDescription
                if value != nil { model.show(error.localizedDescription, isProblem: true) }
            }
        }
    }
}

struct OfflineView: View {
    var body: some View {
        VStack(spacing: 14) {
            Mascot(isOff: true, size: 72)
            Text("Nova is not running").font(.round(18))
            Text("Your thread, tasks and memory come back when it starts.").foregroundStyle(Palette.ink2)
            if let launcher = Launcher.url { Button("Start Nova") { Launcher.open(launcher) }.buttonStyle(.nova(.primary)) }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

private struct OfflineBar: View {
    var body: some View {
        HStack(spacing: 12) {
            Text("Nova is not running. This is how things were.").foregroundStyle(Palette.ink2)
            if let launcher = Launcher.url { Button("Start Nova") { Launcher.open(launcher) }.buttonStyle(LinkButton(size: 13)) }
        }
        .padding(.horizontal, 16).frame(height: 34)
        .novaGlass(.capsule)
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity)
    }
}

/// The installed Nova.app that starts the engine (launcher/NovaLauncher.swift).
enum Launcher {
    static var url: URL? { NSWorkspace.shared.urlForApplication(withBundleIdentifier: "local.nova.assistant") }
    static func open(_ url: URL) { NSWorkspace.shared.openApplication(at: url, configuration: .init()) }
}

/// Laid out text: the brief, skills and notes.
struct ProseView: View {
    let blocks: [Prose.Block]
    var size: CGFloat = 14.5
    /// The first paragraph opens the page: a little larger.
    var hasLead = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            ForEach(Array(blocks.enumerated()), id: \.offset) { index, block in
                switch block {
                case .heading(let text):
                    Text(Prose.inline(text)).font(.round(13)).foregroundStyle(Palette.accentInk)
                        .padding(.top, index == 0 ? 0 : 18).padding(.bottom, 4)
                        .accessibilityAddTraits(.isHeader)
                case .paragraph(let text):
                    let isLead = hasLead && index == 0
                    Text(Prose.inline(text)).font(.body(isLead ? size + 1 : size)).lineSpacing(4)
                        .padding(.bottom, isLead ? 4 : 8)
                case .item(let marker, let text):
                    HStack(alignment: .firstTextBaseline, spacing: 10) {
                        if marker == "\u{2022}" {
                            Dot(colour: Palette.accent.opacity(0.55), size: 5).alignmentGuide(.firstTextBaseline) { $0[.bottom] + 3 }
                        } else {
                            Text(marker).font(.body(size)).foregroundStyle(Palette.ink3).monospacedDigit()
                        }
                        Text(Prose.inline(text)).font(.body(size)).lineSpacing(3.5)
                    }
                    .padding(.vertical, 5)
                    .accessibilityElement(children: .combine)
                case .code(let text):
                    Text(text).font(.system(size: 12.5, design: .monospaced)).padding(12)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(Palette.fill, in: .rect(cornerRadius: 10)).padding(.vertical, 6)
                }
            }
        }
        .textSelection(.enabled)
        .frame(maxWidth: 620, alignment: .leading)
    }
}
