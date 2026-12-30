// Nova.app launcher: runs nova.py, restarts it if it crashes, stops it on quit.
//
// A quit on purpose stays quit: nova.py exits with deliberateQuitCode after menu bar "Quit Nova", SIGTERM
// or Ctrl+C (novakit/app/quitting.py), and dying from SIGTERM or SIGINT counts too; the launcher then exits as well.
// `nova stop` sends SIGTERM to this launcher, which interrupts nova.py and exits. Anything else (an
// exception, a crash, SIGKILL) is restarted, giving up after 5 quick failures in a row.
//
// Being a real app bundle gives Nova its own name in macOS privacy prompts
// ("Nova would like to access the microphone") and lets it start at login.
import AppKit
import CoreLocation
import Foundation
import UserNotifications

// Location mode (novakit/assistant/location.py): `Nova --locate status|fix|geocode|request|watch`. It runs here, in Nova.app's
// own executable, so macOS asks "Nova" for location permission (bundle local.nova.assistant), not Python.
// It prints one JSON line (watch: one per update) and exits; it never starts nova.py.
if CommandLine.arguments.count > 1 && CommandLine.arguments[1] == "--locate" {
    NovaLocate.main(Array(CommandLine.arguments.dropFirst(2)))
}

// Notification mode (novakit/platform/mac/notify.py): `Nova --notify` reads {"title", "body"} from its input and shows
// it from Nova.app's own executable, so it carries Nova's name and icon. The first one makes macOS ask the user.
// Exit code: 0 shown, 3 the user does not allow Nova's notifications, 1 anything else.
if CommandLine.arguments.count > 1 && CommandLine.arguments[1] == "--notify" {
    showNotification()
}

func showNotification() -> Never {
    guard let input = try? JSONSerialization.jsonObject(with: FileHandle.standardInput.readDataToEndOfFile()),
          let words = input as? [String: String] else { exit(1) }
    let center = UNUserNotificationCenter.current()
    center.requestAuthorization(options: [.alert, .sound]) { allowed, _ in
        guard allowed else { exit(3) }
        let content = UNMutableNotificationContent()
        content.title = words["title"] ?? "Nova"
        content.body = words["body"] ?? ""
        center.add(UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil)) { problem in
            exit(problem == nil ? 0 : 1)
        }
    }
    RunLoop.main.run(until: Date().addingTimeInterval(90))     // the user may take a moment to answer macOS
    exit(1)
}

final class NovaLocate: NSObject, CLLocationManagerDelegate {
    let manager = CLLocationManager()
    var done = false
    var onFix: ((CLLocation) -> Void)?
    var onFail: ((Error) -> Void)?
    var onAuth: ((CLAuthorizationStatus) -> Void)?

    static func name(_ s: CLAuthorizationStatus) -> String {
        switch s.rawValue {
        case 0: return "not_determined"
        case 1: return "restricted"
        case 2: return "denied"
        case 3, 4: return "authorized"
        default: return "unknown"
        }
    }

    static func emit(_ obj: [String: Any]) {
        if let data = try? JSONSerialization.data(withJSONObject: obj),
           let line = String(data: data, encoding: .utf8) {
            print(line)
            fflush(stdout)
        }
    }

    static func fixInfo(_ l: CLLocation) -> [String: Any] {
        return ["status": "authorized", "lat": l.coordinate.latitude, "lng": l.coordinate.longitude,
                "acc": l.horizontalAccuracy, "age": -l.timestamp.timeIntervalSinceNow]
    }

    func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        if let l = locations.last { onFix?(l) }
    }

    func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {
        onFail?(error)
    }

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        onAuth?(manager.authorizationStatus)
    }

    // Runs the main run loop (CoreLocation and CLGeocoder answer on it) until done or the time is up.
    func spin(_ seconds: Double) {
        let end = Date().addingTimeInterval(seconds)
        while !done && Date() < end {
            _ = RunLoop.main.run(mode: .default, before: min(end, Date().addingTimeInterval(0.1)))
        }
    }

    static func main(_ args: [String]) -> Never {
        let cmd = args.first ?? "status"
        let timeout = max(1, min(Double(args.count > 1 ? args[1] : "") ?? 8, 300))
        let me = NovaLocate()
        me.manager.delegate = me
        me.manager.desiredAccuracy = kCLLocationAccuracyKilometer
        let enabled = CLLocationManager.locationServicesEnabled()
        let status = me.manager.authorizationStatus
        let authorized = enabled && (status.rawValue == 3 || status.rawValue == 4)
        switch cmd {
        case "request":
            // The only command that can show the macOS prompt; Nova calls it after a spoken heads-up.
            if enabled && status.rawValue == 0 {
                me.onAuth = { s in if s.rawValue != 0 { me.done = true } }
                me.manager.requestWhenInUseAuthorization()
                me.spin(timeout)
            }
            emit(["status": name(me.manager.authorizationStatus), "enabled": enabled])
        case "fix":
            guard authorized else { emit(["status": name(status), "enabled": enabled]); exit(0) }
            if let l = me.manager.location, -l.timestamp.timeIntervalSinceNow < 120 {
                emit(fixInfo(l))
                exit(0)
            }
            me.onFix = { l in if !me.done { emit(fixInfo(l)); me.done = true } }
            me.onFail = { e in if !me.done { emit(["status": "authorized", "error": "\((e as NSError).code)"]); me.done = true } }
            me.manager.requestLocation()
            me.spin(timeout)
            if !me.done { emit(["status": "authorized", "error": "timeout"]) }
        case "geocode":
            // "lat lng" on stdin, so the point never shows in the process list.
            let parts = (readLine() ?? "").split(separator: " ").compactMap { Double($0) }
            guard parts.count == 2 else { emit(["error": "bad input"]); exit(0) }
            CLGeocoder().reverseGeocodeLocation(CLLocation(latitude: parts[0], longitude: parts[1])) { marks, err in
                if let p = marks?.first {
                    emit(["city": p.locality ?? p.subAdministrativeArea ?? "", "region": p.administrativeArea ?? "",
                          "country": p.country ?? "", "country_code": p.isoCountryCode ?? "",
                          "timezone": p.timeZone?.identifier ?? ""])
                } else {
                    emit(["error": err.map { "\(($0 as NSError).code)" } ?? "none"])
                }
                me.done = true
            }
            me.spin(timeout)
            if !me.done { emit(["error": "timeout"]) }
        case "watch":
            // Significant-change updates until Nova closes our stdin (so this never outlives Nova).
            guard authorized else { emit(["status": name(status), "enabled": enabled]); exit(0) }
            DispatchQueue.global().async {
                while readLine() != nil {}
                exit(0)
            }
            me.onFix = { l in emit(fixInfo(l)) }
            me.manager.startMonitoringSignificantLocationChanges()
            while true { _ = RunLoop.main.run(mode: .default, before: Date().addingTimeInterval(1)) }
        default:
            emit(["status": name(status), "enabled": enabled])
        }
        exit(0)
    }
}

let home = FileManager.default.homeDirectoryForCurrentUser.path
// The Nova folder: NOVA_DIR when set, else the folder install.sh built this app from (NovaDir in Info.plist),
// else ~/Nova (where the disk image installs it).
let bundledDir = Bundle.main.object(forInfoDictionaryKey: "NovaDir") as? String
let projectDir = ProcessInfo.processInfo.environment["NOVA_DIR"]
    ?? ((bundledDir?.isEmpty == false) ? bundledDir! : "\(home)/Nova")
let python = "\(projectDir)/.venv/bin/python"
// nova.py runs in NovaCore.app (launcher/NovaCore.c), so macOS shows "Nova", not "Python", with no Dock icon.
let core = Bundle.main.bundlePath + "/Contents/Helpers/NovaCore.app/Contents/MacOS/Nova"
let haveCore = FileManager.default.isExecutableFile(atPath: core)
let logDir = ProcessInfo.processInfo.environment["NOVA_LOG_DIR"] ?? "\(home)/Library/Logs/voice-assistant"
try? FileManager.default.createDirectory(atPath: logDir, withIntermediateDirectories: true)
let logPath = "\(logDir)/nova.log"
// The log holds what was said, so only this user can read it, and it does not grow for ever: one older part is kept.
// Everything writes it in append mode, so it can be cut while Nova runs: looked at here and every few seconds.
let logLimit = Int(ProcessInfo.processInfo.environment["NOVA_LOG_LIMIT"] ?? "") ?? 20_000_000

func rotateLog() {
    guard let size = (try? FileManager.default.attributesOfItem(atPath: logPath))?[.size] as? Int, size > logLimit
    else { return }
    try? FileManager.default.removeItem(atPath: logPath + ".1")
    try? FileManager.default.copyItem(atPath: logPath, toPath: logPath + ".1")
    truncate(logPath, 0)
}

rotateLog()
if !FileManager.default.fileExists(atPath: logPath) {
    FileManager.default.createFile(atPath: logPath, contents: nil, attributes: [.posixPermissions: 0o600])
}
let logCheck = DispatchSource.makeTimerSource(queue: .global())
logCheck.schedule(deadline: .now() + 5, repeating: 5)
logCheck.setEventHandler { rotateLog() }
logCheck.resume()

var child: Process?
var quitting = false

// nova.py's exit code for a quit the user asked for (quitting.QUIT_EXIT_CODE in novakit/app/quitting.py).
let deliberateQuitCode: Int32 = 86

func quitOnPurpose(_ p: Process) -> Bool {
    switch p.terminationReason {
    case .exit: return p.terminationStatus == deliberateQuitCode
    case .uncaughtSignal: return p.terminationStatus == SIGTERM || p.terminationStatus == SIGINT
    @unknown default: return false
    }
}

func stopChild() {
    quitting = true
    if let c = child, c.isRunning {
        c.interrupt()                       // SIGINT: nova.py shuts down its helpers cleanly
        let deadline = Date().addingTimeInterval(4)
        while c.isRunning && Date() < deadline { usleep(100_000) }
        if c.isRunning { c.terminate() }
    }
}

for sig in [SIGTERM, SIGINT, SIGHUP] {
    signal(sig, SIG_IGN)
    let src = DispatchSource.makeSignalSource(signal: sig, queue: .main)
    src.setEventHandler { stopChild(); exit(0) }
    src.resume()
    _ = Unmanaged.passRetained(src)
}

DispatchQueue.global().async {
    var failures = 0
    while !quitting {
        let p = Process()
        // After two quick failures Python runs it directly, in case NovaCore itself is what fails.
        let useCore = haveCore && failures < 2
        p.executableURL = URL(fileURLWithPath: useCore ? core : python)
        var env = ProcessInfo.processInfo.environment
        env["NOVA_PYTHON"] = useCore ? python : nil
        env["NOVA_CORE"] = useCore ? core : nil     // Nova's windows start with it too (paths.python)
        p.environment = env
        p.arguments = ["-u", "\(projectDir)/nova.py"]
        p.currentDirectoryURL = URL(fileURLWithPath: projectDir)
        let fd = open(logPath, O_WRONLY | O_APPEND)
        if fd >= 0 {
            let log = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
            p.standardOutput = log
            p.standardError = log
        }
        let started = Date()
        do {
            try p.run()
        } catch {
            NSLog("Nova: cannot start \(python): \(error)")
            exit(1)
        }
        child = p
        p.waitUntilExit()
        if quitting { break }
        if quitOnPurpose(p) {
            NSLog("Nova: nova.py quit on purpose; not starting it again.")
            quitting = true
            break
        }
        // Crashed or exited: restart, backing off if it keeps failing quickly.
        failures = Date().timeIntervalSince(started) < 30 ? failures + 1 : 0
        if failures >= 5 {
            NSLog("Nova: nova.py keeps exiting, giving up. See \(logPath)")
            exit(1)
        }
        sleep(UInt32(min(30, 2 << failures)))
    }
    exit(0)
}

// Opening Nova.app again (Finder, Spotlight, the Dock) opens the menu bar command box, so it is reachable
// even when the menu bar icon hides behind the camera notch (Freefall main.swift applicationShouldHandleReopen).
func openCommandBox() {
    let dataDir = ProcessInfo.processInfo.environment["NOVA_DATA_DIR"]
        ?? "\(home)/Library/Application Support/Nova"
    let path = "\(dataDir)/menubar.sock"
    let fd = socket(AF_UNIX, SOCK_STREAM, 0)
    guard fd >= 0 else { return }
    defer { close(fd) }
    var addr = sockaddr_un()
    addr.sun_family = sa_family_t(AF_UNIX)
    let bytes = Array(path.utf8)
    guard bytes.count < MemoryLayout.size(ofValue: addr.sun_path) else { return }
    withUnsafeMutableBytes(of: &addr.sun_path) { buf in
        for (i, b) in bytes.enumerated() { buf[i] = b }
    }
    let ok = withUnsafePointer(to: &addr) {
        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
            connect(fd, $0, socklen_t(MemoryLayout<sockaddr_un>.size))
        }
    }
    guard ok == 0 else { return }
    let line = Array("{\"cmd\": \"open_box\"}\n".utf8)
    _ = line.withUnsafeBufferPointer { write(fd, $0.baseAddress, $0.count) }
    var reply = [UInt8](repeating: 0, count: 256)
    _ = read(fd, &reply, reply.count)
}

final class LauncherDelegate: NSObject, NSApplicationDelegate {
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        DispatchQueue.global().async { openCommandBox() }
        return false
    }
}

let launcherDelegate = LauncherDelegate()
NSApplication.shared.delegate = launcherDelegate
NSApplication.shared.setActivationPolicy(.accessory)   // LSUIElement: no Dock icon
NSApplication.shared.run()
