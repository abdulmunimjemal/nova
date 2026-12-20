// meeting_audio: what one app plays (the other people in a call), as 16 kHz mono float32 on stdout.
//
//   meeting_audio "Microsoft Teams"
//
// ScreenCaptureKit app audio: never opens a microphone, so the call's own mic is untouched. Uses the Screen
// Recording permission Nova already has for screenshots. The app is matched by name, and its helper processes
// (Teams ModuleHost, Chrome Helper) are included through the bundle id prefix, since they are what plays the
// sound. Video is captured at 2x2 pixels once a second only because a stream needs a display filter.
//
// Exit codes: 2 no such app running, 3 no permission or capture failed, 4 bad arguments.
// stderr: one line per problem. stdin closed or SIGTERM: stop.

import Foundation
import ScreenCaptureKit
import CoreMedia
import AVFoundation

setvbuf(stdout, nil, _IONBF, 0)
let out = FileHandle.standardOutput

func fail(_ code: Int32, _ msg: String) -> Never {
    FileHandle.standardError.write((msg + "\n").data(using: .utf8)!)
    exit(code)
}

guard CommandLine.arguments.count >= 2 else { fail(4, "usage: meeting_audio <app name> [sample rate]") }
let wanted = CommandLine.arguments[1].lowercased().replacingOccurrences(of: ".app", with: "")

final class Sink: NSObject, SCStreamOutput, SCStreamDelegate {
    func stream(_ stream: SCStream, didOutputSampleBuffer sb: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .audio, sb.isValid else { return }
        try? sb.withAudioBufferList { abl, _ in
            // Float32, 1 channel (configured): the first buffer is the whole frame.
            guard let buf = abl.first, let data = buf.mData, buf.mDataByteSize > 0 else { return }
            out.write(Data(bytes: data, count: Int(buf.mDataByteSize)))
        }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        fail(3, "capture stopped: \(error.localizedDescription)")
    }
}

let sink = Sink()
var stream: SCStream?

Task {
    let content: SCShareableContent
    do {
        content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false)
    } catch {
        fail(3, "no screen recording permission: \(error.localizedDescription)")
    }
    guard let display = content.displays.first else { fail(3, "no display") }
    let filter: SCContentFilter
    let label: String
    if wanted == "--all" {           // every app's sound (checks only, e.g. what Nova's own speaker plays)
        filter = SCContentFilter(display: display, excludingApplications: [], exceptingWindows: [])
        label = "all sound"
    } else {
        guard let main = content.applications.first(where: {
            $0.applicationName.lowercased() == wanted || $0.bundleIdentifier.lowercased() == wanted
        }) else { fail(2, "\(wanted) is not running") }
        let prefix = main.bundleIdentifier
        let apps = content.applications.filter { $0.bundleIdentifier == prefix || $0.bundleIdentifier.hasPrefix(prefix + ".") }
        filter = SCContentFilter(display: display, including: apps, exceptingWindows: [])
        label = "\(main.applicationName) (\(apps.count) processes)"
    }
    let cfg = SCStreamConfiguration()
    cfg.capturesAudio = true
    cfg.sampleRate = CommandLine.arguments.count >= 3 ? (Int(CommandLine.arguments[2]) ?? 16000) : 16000  // 48000 for checks
    cfg.channelCount = 1
    cfg.excludesCurrentProcessAudio = true
    cfg.width = 2
    cfg.height = 2
    cfg.minimumFrameInterval = CMTime(value: 1, timescale: 1)
    cfg.queueDepth = 3
    let s = SCStream(filter: filter, configuration: cfg, delegate: sink)
    do {
        try s.addStreamOutput(sink, type: .audio, sampleHandlerQueue: DispatchQueue(label: "audio"))
        try s.addStreamOutput(sink, type: .screen, sampleHandlerQueue: DispatchQueue(label: "screen"))
        try await s.startCapture()
    } catch {
        fail(3, "capture failed: \(error.localizedDescription)")
    }
    stream = s
    FileHandle.standardError.write("capturing \(label)\n".data(using: .utf8)!)
}

// Stop when the parent goes away (stdin closes) or on SIGTERM.
signal(SIGTERM) { _ in exit(0) }
Thread {
    while FileHandle.standardInput.availableData.count > 0 {}
    exit(0)
}.start()
RunLoop.main.run()
