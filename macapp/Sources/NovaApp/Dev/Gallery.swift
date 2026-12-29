import AppKit
import SwiftUI

/// Development only (`--gallery`): pieces of Nova that float over other apps, in one ordinary window over different
/// backgrounds, so they can be looked at without Nova, the microphone or the real panels.
final class GalleryApp: NSObject, NSApplicationDelegate {
    private let options: Options
    private var window: NSWindow?

    init(options: Options) { self.options = options }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let view = options.meetingScene.map { AnyView(MeetingGallery(scene: $0)) }
            ?? (options.showsCards ? AnyView(BoxGallery()) : AnyView(MascotGallery()))
        let host = NSHostingController(rootView: view)
        host.sizingOptions = []
        // The box takes the keyboard when it opens; the meeting windows never do.
        let window = options.showsCards ? ShotWindow(contentViewController: host) : NSWindow(contentViewController: host)
        window.styleMask = [.titled, .closable, .resizable, .fullSizeContentView]
        window.titlebarAppearsTransparent = true
        window.titleVisibility = .hidden
        for kind in [NSWindow.ButtonType.closeButton, .miniaturizeButton, .zoomButton] { window.standardWindowButton(kind)?.isHidden = true }
        window.setContentSize(options.size ?? CGSize(width: 1180, height: 900))
        window.isReleasedWhenClosed = false
        options.isShot ? window.orderBack(nil) : window.orderFrontRegardless()
        self.window = window
        print("window \(window.windowNumber)")
        fflush(stdout)
    }
}

/// The floating mascot in its states, on the grey the old pictures used.
private struct MascotGallery: View {
    private static let states: [(name: String, line: [String: JSONValue])] = [
        ("sleeping", ["state": "sleeping"]),
        ("listening, to everything", ["state": "listening", "mode": "active", "level": .number(0.6)]),
        ("thinking", ["state": "thinking"]),
        ("speaking", ["state": "speaking", "talk": .object(["in": .number(0), "every": .number(0.12), "levels": .array(
            [0.2, 0.8, 0.5, 0.9, 0.1, 0.6, 0.7, 0.3].map { .number($0) })])]),
        ("acting", ["state": "acting", "caption": "Opening Safari"]),
        ("problem", ["state": "error"]),
    ]

    var body: some View {
        LazyVGrid(columns: Array(repeating: GridItem(.fixed(220), spacing: 0), count: 3), spacing: 0) {
            ForEach(Self.states, id: \.name) { state in
                Page(line: state.line).frame(width: MascotPlace.size.width, height: MascotPlace.size.height)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color(red: 0.435, green: 0.498, blue: 0.584))
        .ignoresSafeArea()
    }

    private struct Page: NSViewRepresentable {
        let line: [String: JSONValue]
        func makeNSView(context: Context) -> MascotPage {
            let page = MascotPage()
            page.drawsWhenCovered()
            page.apply(line)
            // A problem and a caption pass by themselves; for a picture they stay.
            Task { [weak page] in
                while let page { page.apply(line); try? await Task.sleep(for: .seconds(1)) }
            }
            return page
        }
        func updateNSView(_ page: MascotPage, context: Context) {}
    }
}

/// The menu bar box on live data, over a white page, a dark film and a busy photo.
private struct BoxGallery: View {
    @ViewState private var model = AppModel(folder: .current)

    var body: some View {
        HStack(spacing: 0) {
            ForEach(Backdrop.allCases, id: \.self) { backdrop in
                BoxView(model: model, showMeeting: {}, open: { _ in }, quit: {}, close: {})
                    .padding(.top, 34)
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
                    .background(backdrop).clipped()
            }
        }
        .ignoresSafeArea()
        .onAppear { model.start() }
    }
}

/// What can lie under a window that floats.
enum Backdrop: View, CaseIterable {
    case page, film, photo

    var body: some View {
        switch self {
        case .page:
            Color.white.overlay(alignment: .topLeading) {
                Text(String(repeating: "The quarterly deck is ready for review. Please read section four before Monday. ", count: 70))
                    .font(.system(size: 14)).foregroundStyle(.black).lineSpacing(6).padding(28)
            }
        case .film:
            ZStack {
                LinearGradient(colors: [Color(white: 0.03), Color(red: 0.07, green: 0.1, blue: 0.16)], startPoint: .top, endPoint: .bottom)
                RadialGradient(colors: [.orange.opacity(0.55), .clear], center: .init(x: 0.7, y: 0.25), startRadius: 0, endRadius: 260)
                RadialGradient(colors: [.teal.opacity(0.3), .clear], center: .init(x: 0.15, y: 0.7), startRadius: 0, endRadius: 300)
            }
        case .photo:
            Canvas { context, size in
                var seed: UInt64 = 7
                func next() -> Double { seed = seed &* 6364136223846793005 &+ 1442695040888963407; return Double(seed >> 33) / Double(1 << 31) }
                context.fill(Path(CGRect(origin: .zero, size: size)), with: .color(Color(red: 0.35, green: 0.55, blue: 0.4)))
                for _ in 0..<420 {
                    let r = 8 + next() * 54
                    let spot = CGRect(x: next() * size.width - r, y: next() * size.height - r, width: r * 2, height: r * (0.6 + next()))
                    context.fill(Path(ellipseIn: spot), with: .color(Color(hue: next(), saturation: 0.35 + next() * 0.6, brightness: 0.2 + next() * 0.8)))
                }
            }
        }
    }
}
