import AppKit

final class AppDelegate: NSObject, NSApplicationDelegate {
    private let options: Options
    private let model = AppModel(folder: .current)
    private let router = Router()
    private var mascot: MascotPanel?
    private var meeting: MeetingController?
    private var menuBar: MenuBarItem?
    private var mainWindow: MainWindow?
    private var setup: SetupWindow?
    private var server: SocketServer?
    private var signals: [DispatchSourceSignal] = []

    init(options: Options) { self.options = options }

    func applicationDidFinishLaunching(_ notification: Notification) {
        model.hasPipe = options.isPiped
        setup = SetupWindow(model: model, isShot: options.isShot) { [weak self] in self?.open(nil) }
        mainWindow = MainWindow(model: model, router: router, options: options,
                                openSetup: { [weak self] in self?.setup?.open() },
                                showMeeting: { [weak self] in self?.meeting?.show(true) })
        NSApp.mainMenu = mainMenu()
        if !options.isShot {
            mascot = MascotPanel(model: model, capturable: options.isCapturable,
                                 openWindow: { [weak self] in self?.open(nil) },
                                 openBox: { [weak self] in self?.menuBar?.openBox() })
            menuBar = MenuBarItem(model: model, open: { [weak self] in self?.open($0) },
                                  showMeeting: { [weak self] in self?.meeting?.show(true) },
                                  openSetup: { [weak self] in self?.setup?.open() },
                                  quit: { [weak self] in self?.quitEngine() })
            listen()
            quitOnSignals()
        }
        if !options.isShot || options.showsMeeting {
            meeting = MeetingController(model: model, options: options, mascot: { [weak self] in self?.mascot?.frame },
                                        openNotes: { [weak self] in self?.openMeeting($0) })
        }
        if options.isPiped { EnginePipe.follow { [weak self] in self?.take($0) } }
        model.start()
        router.detail = options.detail
        if options.opens, options.detail == "setup" { setup?.open() } else if options.opens { open(options.page) }
        if options.isShot, let number = setup?.windowNumber {
            print("window \(number)")
            fflush(stdout)
        } else if options.showsMeeting {
            Task {
                while meeting?.windowNumbers.isEmpty ?? true { try? await Task.sleep(for: .milliseconds(50)) }
                print((meeting?.windowNumbers ?? []).map { "window \($0)" }.joined(separator: "\n"))
                fflush(stdout)
            }
        } else if options.isShot, let window = mainWindow?.window {
            Task {
                while !model.hasLoadedPage, model.link != .offline { try? await Task.sleep(for: .milliseconds(50)) }
                print("window \(window.windowNumber)")
                fflush(stdout)
            }
        }
    }

    func applicationWillTerminate(_ notification: Notification) { server?.stop() }

    func applicationShouldHandleReopen(_ app: NSApplication, hasVisibleWindows: Bool) -> Bool {
        if !hasVisibleWindows { open(nil) }
        return false
    }

    private func open(_ page: Page?) { mainWindow?.open(page) }

    private func openMeeting(_ id: Ref) {
        router.page = .meetings
        router.detail = id.description
        open(.meetings)
    }

    private func take(_ line: EnginePipe.Line) {
        mascot?.take(line)
        switch line {
        case .mood(let mood): model.enter(mood)
        case .alarm(let text): model.setAlarm(text)
        case .mode(let active): model.setMode(active: active)
        case .quit: NSApp.terminate(nil)
        case .look(let look): MascotLooks.shared.look = MascotLook(look)
        case .level, .caption, .show, .talk, .feel: break
        }
    }

    // MARK: Commands from the engine (novakit/ui/README.md, the menu bar socket)

    private func listen() {
        let server = SocketServer(path: model.api.folder.appSocket) { [weak self] command in
            let name = command["cmd"]?.string ?? ""
            let section = command["section"]?.string
            if name == "open", let section, section != "setup", Page(rawValue: section) == nil {
                return ["ok": false, "error": "Unknown section."]
            }
            guard ["ping", "open", "close", "open_box", "state", "meeting_panel", "quit"].contains(name) else {
                return ["ok": false, "error": "Unknown command."]
            }
            DispatchQueue.main.async { self?.obey(name, command) }
            return ["ok": true]
        }
        self.server = server
        let model = model
        Thread.detachNewThread {
            if !server.start() {
                DispatchQueue.main.async { model.show("Nova cannot reach this window.", isProblem: true) }
            }
        }
    }

    private func obey(_ name: String, _ command: JSONValue) {
        switch name {
        case "open":
            let section = command["section"]?.string
            if let detail = command["detail"] { router.detail = Ref(detail).description }
            if section == "setup" { setup?.open() } else { open(section.flatMap(Page.init)) }
        case "close": mainWindow?.close()
        case "open_box": menuBar?.openBox()
        // Shown or hidden as asked, or the other way round from now (the shortcut).
        case "meeting_panel":
            if let shows = command["show"]?.bool { meeting?.show(shows) } else { meeting?.toggle() }
        case "state":
            if let on = command["listening"]?.bool { model.setListening(on) }
            if let mode = command["mode"]?.string { model.setMode(active: mode == "active") }
        case "quit": NSApp.terminate(nil)
        default: break
        }
    }

    /// Quit means all of Nova. The engine then closes this app; when it is not there, the app closes itself.
    private func quitEngine() {
        model.command(["cmd": "quit"]) { [options] reply in
            if reply?["ok"]?.bool != true || !options.isPiped { NSApp.terminate(nil) }
        }
    }

    private func quitOnSignals() {
        for number in [SIGTERM, SIGINT] {
            signal(number, SIG_IGN)
            let source = DispatchSource.makeSignalSource(signal: number, queue: .main)
            source.setEventHandler { NSApp.terminate(nil) }
            source.resume()
            signals.append(source)
        }
    }

    // MARK: The menus at the top of the screen while the window is open

    private func mainMenu() -> NSMenu {
        let bar = NSMenu()
        func menu(_ title: String, _ items: [NSMenuItem]) {
            let holder = NSMenuItem()
            let menu = NSMenu(title: title)
            items.forEach(menu.addItem)
            holder.submenu = menu
            bar.addItem(holder)
        }
        func plain(_ title: String, _ action: String, _ key: String,
                   _ modifiers: NSEvent.ModifierFlags = .command) -> NSMenuItem {
            let item = NSMenuItem(title: title, action: Selector((action)), keyEquivalent: key)
            item.keyEquivalentModifierMask = modifiers
            return item
        }
        menu("Nova", [
            actionItem("Settings\u{2026}", key: ",") { [weak self] in self?.open(.settings) },
            .separator(),
            plain("Hide Nova", "hide:", "h"), plain("Hide Others", "hideOtherApplications:", "h", [.command, .option]),
            .separator(),
            actionItem("Quit Nova", key: "q") { [weak self] in self?.quitEngine() },
        ])
        menu("Edit", [
            plain("Undo", "undo:", "z"), plain("Redo", "redo:", "z", [.command, .shift]), .separator(),
            plain("Cut", "cut:", "x"), plain("Copy", "copy:", "c"), plain("Paste", "paste:", "v"),
            plain("Select All", "selectAll:", "a"), .separator(),
            actionItem("Search Thread", key: "f") { [weak self] in
                self?.open(.thread)
                self?.router.wantsSearch = true
            },
        ])
        menu("Go", Page.allCases.enumerated().map { index, page in
            actionItem(page.title, key: "\(index + 1)") { [weak self] in self?.open(page) }
        } + [.separator(), actionItem("Type to Nova", key: "k") { [weak self] in self?.menuBar?.openBox() }])
        menu("Window", [plain("Close", "performClose:", "w"), plain("Minimize", "performMiniaturize:", "m"),
                        plain("Show Sidebar", "toggleSidebar:", "s", [.command, .control])])
        return bar
    }
}
