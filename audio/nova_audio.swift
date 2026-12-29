// Nova audio engine: microphone in, speech out, with macOS echo cancellation.
//
// Uses AVAudioEngine with voice processing (the same echo canceller FaceTime
// uses), so the microphone does not hear Nova's own voice and the user can
// interrupt it mid-sentence.
//
// Protocol: framed binary messages, 1 type byte + 4 byte little-endian length + payload.
// stdin  (from Python):
//   'P' id:u32 + float32 mono 48 kHz samples   queue audio to play
//   'F' (empty)                                stop playback now, drop the queue
//   'O' / 'C' (empty)                          guest only: open / close the microphone
//   'Q' (empty)                                quit
// stdout (to Python):
//   'M' float32 mono 16 kHz samples            echo-cancelled microphone audio
//   'D' id:u32                                 that buffer has been played out loud
//   'R' (empty)                                ready
//   'I' UTF-8 JSON {name, uid, fallback}       the microphone in use (fallback: the chosen one is missing)
//   'U' (empty)                                some app started or stopped recording
//
// NOVA_MIC_GUEST=1: another app has the microphone. This process then plays only: no input node, no voice processing,
// nothing that could reconfigure the other app's audio. 'O' listens beside it with a plain engine, 'C' stops that.
//
// Microphone picker: NOVA_MIC=<device UID or name> opens that input instead of the system default.
// When it is not connected, the default is used and 'I' says fallback=true. Exit code 5: the chosen
// microphone was found but could not be opened (the Python side then retries on the default).
// `nova_audio --list-inputs` prints the input devices as JSON and exits without opening any microphone.
import AVFoundation
import CoreAudio
import Foundation

struct InputDevice { let id: AudioDeviceID; let uid: String; let name: String }

func deviceString(_ id: AudioDeviceID, _ selector: AudioObjectPropertySelector) -> String {
    var s: Unmanaged<CFString>? = nil
    var addr = AudioObjectPropertyAddress(mSelector: selector, mScope: kAudioObjectPropertyScopeGlobal,
                                          mElement: kAudioObjectPropertyElementMain)
    var size = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
    guard AudioObjectGetPropertyData(id, &addr, 0, nil, &size, &s) == noErr, let v = s else { return "" }
    return v.takeRetainedValue() as String
}

func inputDevices() -> [InputDevice] {
    var addr = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDevices, mScope: kAudioObjectPropertyScopeGlobal,
                                          mElement: kAudioObjectPropertyElementMain)
    var size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(AudioObjectID(kAudioObjectSystemObject), &addr, 0, nil, &size) == noErr else { return [] }
    var ids = [AudioDeviceID](repeating: 0, count: Int(size) / MemoryLayout<AudioDeviceID>.size)
    guard AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &addr, 0, nil, &size, &ids) == noErr else { return [] }
    return ids.compactMap { id in
        var saddr = AudioObjectPropertyAddress(mSelector: kAudioDevicePropertyStreams, mScope: kAudioObjectPropertyScopeInput,
                                               mElement: kAudioObjectPropertyElementMain)
        var ssize: UInt32 = 0
        guard AudioObjectGetPropertyDataSize(id, &saddr, 0, nil, &ssize) == noErr, ssize > 0 else { return nil }
        return InputDevice(id: id, uid: deviceString(id, kAudioDevicePropertyDeviceUID),
                           name: deviceString(id, kAudioObjectPropertyName))
    }
}

func defaultInputID() -> AudioDeviceID {
    var id = AudioDeviceID(0)
    var addr = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDefaultInputDevice,
                                          mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    var size = UInt32(MemoryLayout<AudioDeviceID>.size)
    _ = AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &addr, 0, nil, &size, &id)
    return id
}

func defaultOutputID() -> AudioDeviceID {
    var id = AudioDeviceID(0)
    var addr = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDefaultOutputDevice,
                                          mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    var size = UInt32(MemoryLayout<AudioDeviceID>.size)
    _ = AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &addr, 0, nil, &size, &id)
    return id
}

func deviceUInt32(_ id: AudioDeviceID, _ selector: AudioObjectPropertySelector, _ scope: AudioObjectPropertyScope) -> UInt32? {
    var v = UInt32(0)
    var addr = AudioObjectPropertyAddress(mSelector: selector, mScope: scope, mElement: kAudioObjectPropertyElementMain)
    var size = UInt32(MemoryLayout<UInt32>.size)
    return AudioObjectGetPropertyData(id, &addr, 0, nil, &size, &v) == noErr ? v : nil
}

// Headphones, earbuds or a headset: Nova's voice cannot reach the microphone through the air, so it needs no
// echo cancellation and can play untouched. Built-in speakers and anything unknown count as speakers.
func outputIsPrivate(_ id: AudioDeviceID) -> Bool {
    let transport = deviceUInt32(id, kAudioDevicePropertyTransportType, kAudioObjectPropertyScopeGlobal) ?? 0
    if transport == kAudioDeviceTransportTypeBluetooth || transport == kAudioDeviceTransportTypeBluetoothLE { return true }
    if transport == kAudioDeviceTransportTypeBuiltIn,
       deviceUInt32(id, kAudioDevicePropertyDataSource, kAudioObjectPropertyScopeOutput) == 0x6864706E { return true }  // 'hdpn'
    let name = deviceString(id, kAudioObjectPropertyName).lowercased()
    return ["headphone", "headset", "airpods", "buds", "earphone"].contains { name.contains($0) }
}

func jsonString(_ obj: Any) -> String {
    guard let d = try? JSONSerialization.data(withJSONObject: obj, options: [.sortedKeys]) else { return "{}" }
    return String(decoding: d, as: UTF8.self)
}

if CommandLine.arguments.contains("--list-inputs") {
    let def = defaultInputID()
    print(jsonString(inputDevices().map { ["uid": $0.uid, "name": $0.name, "default": $0.id == def] }))
    exit(0)
}

/// The chosen microphone: exact UID first, then exact name, then a name that contains the choice.
func chosenInput(_ choice: String) -> InputDevice? {
    let all = inputDevices()
    let c = choice.lowercased()
    return all.first { $0.uid == choice } ?? all.first { $0.name.lowercased() == c }
        ?? all.first { !c.isEmpty && $0.name.lowercased().contains(c) }
}

let out = FileHandle.standardOutput
let writeQueue = DispatchQueue(label: "nova.audio.write")

func send(_ type: UInt8, _ payload: Data) {
    var header = Data([type])
    var n = UInt32(payload.count).littleEndian
    header.append(Data(bytes: &n, count: 4))
    writeQueue.async {
        out.write(header)
        if !payload.isEmpty { out.write(payload) }
    }
}

func readExact(_ n: Int) -> Data? {
    var d = Data()
    while d.count < n {
        let chunk = FileHandle.standardInput.readData(ofLength: n - d.count)
        if chunk.isEmpty { return nil }
        d.append(chunk)
    }
    return d
}

let guest = ProcessInfo.processInfo.environment["NOVA_MIC_GUEST"] == "1"
let engine = AVAudioEngine()
let input: AVAudioInputNode? = guest ? nil : engine.inputNode
let micChoice = ProcessInfo.processInfo.environment["NOVA_MIC"]?.trimmingCharacters(in: .whitespaces) ?? ""
var micFallback = false
var micChosen: InputDevice? = nil
/// Point an engine at the chosen microphone. False: it exists but would not open.
func chooseMicrophone(_ node: AVAudioInputNode) -> Bool {
    guard !micChoice.isEmpty else { return true }
    if let dev = chosenInput(micChoice), let unit = node.audioUnit {
        var id = dev.id
        let st = AudioUnitSetProperty(unit, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, 0, &id,
                                      UInt32(MemoryLayout<AudioDeviceID>.size))
        if st != noErr {
            FileHandle.standardError.write("cannot open the chosen microphone \(dev.name): \(st)\n".data(using: .utf8)!)
            return false
        }
        micChosen = dev
    } else {
        micFallback = true      // not connected: the system default it is
    }
    return true
}
if let input, !chooseMicrophone(input) { exit(5) }
// Create the output side first: enabling voice processing before the output
// node exists makes kAUInitialize fail on the output (-10875).
let output = engine.outputNode
let mixer = engine.mainMixerNode
// NOVA_OUTPUT picks where the voice plays (see below); asked here because headphones need no echo cancellation.
let outputMode = ProcessInfo.processInfo.environment["NOVA_OUTPUT"] ?? "auto"
let outID = defaultOutputID()
// NOVA_NO_VP=1: plain microphone without echo cancellation, for devices that cannot run voice processing
// (some Bluetooth headsets). The Python side falls back to it when the voice-processing mic stays silent.
// On headphones (auto) Nova's voice cannot reach the microphone, so it is plain too: no call processing, no
// microphone mode control in the menu bar, less work. A change of output restarts this helper (exit 3).
let useVP = !guest && ProcessInfo.processInfo.environment["NOVA_NO_VP"] == nil
    && !(outputMode == "auto" && outputIsPrivate(outID))
if useVP, let input {
    do {
        try input.setVoiceProcessingEnabled(true)
    } catch {
        FileHandle.standardError.write("voice processing unavailable: \(error)\n".data(using: .utf8)!)
        exit(2)
    }
}
if useVP, let input, #available(macOS 14.0, *) {
    // Do not turn down the user's music or calls while Nova is listening.
    input.voiceProcessingOtherAudioDuckingConfiguration =
        AVAudioVoiceProcessingOtherAudioDuckingConfiguration(enableAdvancedDucking: false, duckingLevel: .min)
}

// Echo cancellation also runs Nova's own voice through call processing (measured: 1 to 6 kHz raised
// 4 to 5 dB, nothing above 12 kHz: a thin, hoarse voice). NOVA_OUTPUT picks where the voice plays:
// call = through the echo-cancelling engine; clean = a separate plain engine (untouched voice);
// auto = clean on headphones, call on speakers.
let cleanOutput = useVP && (outputMode == "clean" || (outputMode == "auto" && outputIsPrivate(outID)))
let playEngine = cleanOutput ? AVAudioEngine() : engine
let player = AVAudioPlayerNode()
playEngine.attach(player)
let playFormat = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 48000, channels: 1, interleaved: false)!
playEngine.connect(player, to: playEngine.mainMixerNode, format: playFormat)
engine.connect(mixer, to: output, format: output.inputFormat(forBus: 0))
engine.prepare()

/// Send what an engine's microphone hears, as 16 kHz mono. False when its format cannot be converted.
func listen(_ input: AVAudioInputNode) -> Bool {
let inFormat = input.outputFormat(forBus: 0)
// With voice processing on, the input arrives as several identical channels
// (9 on a MacBook Pro). Take channel 0 into a mono buffer, then resample to 16 kHz.
let mono48 = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: inFormat.sampleRate, channels: 1, interleaved: false)!
let micFormat = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 16000, channels: 1, interleaved: false)!
guard let converter = AVAudioConverter(from: mono48, to: micFormat) else {
    FileHandle.standardError.write("cannot convert from \(mono48)\n".data(using: .utf8)!)
    return false
}

input.installTap(onBus: 0, bufferSize: 1024, format: inFormat) { buf, _ in
    guard let src = buf.floatChannelData,
          let mono = AVAudioPCMBuffer(pcmFormat: mono48, frameCapacity: buf.frameLength) else { return }
    mono.frameLength = buf.frameLength
    mono.floatChannelData![0].update(from: src[0], count: Int(buf.frameLength))
    let cap = AVAudioFrameCount(Double(buf.frameLength) * 16000.0 / inFormat.sampleRate + 64)
    guard let conv = AVAudioPCMBuffer(pcmFormat: micFormat, frameCapacity: cap) else { return }
    var fed = false
    var err: NSError?
    converter.convert(to: conv, error: &err) { _, status in
        if fed { status.pointee = .noDataNow; return nil }
        fed = true
        status.pointee = .haveData
        return mono
    }
    let n = Int(conv.frameLength)
    if n > 0, let ch = conv.floatChannelData {
        send(UInt8(ascii: "M"), Data(bytes: ch[0], count: n * 4))
    }
}
return true
}
if let input, !listen(input) { exit(3) }

// The guest's microphone: an engine of its own, so opening and closing it never touches the voice that plays.
var beside: AVAudioEngine?
func openBeside() {
    guard guest, beside == nil else { return }
    let e = AVAudioEngine()
    guard chooseMicrophone(e.inputNode), listen(e.inputNode) else { return }
    e.prepare()
    do { try e.start() } catch {
        FileHandle.standardError.write("the microphone did not open beside another app: \(error)\n".data(using: .utf8)!)
        return
    }
    beside = e
}
func closeBeside() {
    beside?.inputNode.removeTap(onBus: 0)
    beside?.stop()
    beside = nil
}

// Tell the Python side whenever some app starts or stops recording, so it need not ask all the time.
let usersQueue = DispatchQueue(label: "nova.audio.users")
var watched = Set<AudioObjectID>()
let recordingChanged: AudioObjectPropertyListenerBlock = { _, _ in send(UInt8(ascii: "U"), Data()) }
func processAddress(_ selector: AudioObjectPropertySelector) -> AudioObjectPropertyAddress {
    AudioObjectPropertyAddress(mSelector: selector, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
}
func watchProcesses() {
    let system = AudioObjectID(kAudioObjectSystemObject)
    var list = processAddress(kAudioHardwarePropertyProcessObjectList)
    var size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(system, &list, 0, nil, &size) == noErr else { return }
    var ids = [AudioObjectID](repeating: 0, count: Int(size) / MemoryLayout<AudioObjectID>.size)
    guard AudioObjectGetPropertyData(system, &list, 0, nil, &size, &ids) == noErr else { return }
    var running = processAddress(kAudioProcessPropertyIsRunning)     // ...IsRunningInput is never announced (macOS 27)
    for id in ids where !watched.contains(id) { AudioObjectAddPropertyListenerBlock(id, &running, usersQueue, recordingChanged) }
    watched = Set(ids)
}
if #available(macOS 14.2, *) {
    usersQueue.async {
        var list = processAddress(kAudioHardwarePropertyProcessObjectList)
        AudioObjectAddPropertyListenerBlock(AudioObjectID(kAudioObjectSystemObject), &list, usersQueue) { _, _ in
            watchProcesses()
            send(UInt8(ascii: "U"), Data())
        }
        watchProcesses()
    }
}

do {
    try engine.start()
} catch {
    FileHandle.standardError.write("engine start failed: \(error)\n".data(using: .utf8)!)
    exit(micChosen != nil ? 5 : 4)
}
if cleanOutput {
    do {
        try playEngine.start()
    } catch {
        FileHandle.standardError.write("speaker start failed: \(error)\n".data(using: .utf8)!)
        exit(3)
    }
    NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: playEngine, queue: nil) { _ in
        FileHandle.standardError.write("speaker changed; restarting\n".data(using: .utf8)!)
        exit(3)
    }
}
player.play()
// A device was connected or removed: the engine stops delivering audio. Exit so the Python side
// restarts the helper on the new default devices within a second.
NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: engine, queue: nil) { _ in
    FileHandle.standardError.write("audio devices changed; restarting\n".data(using: .utf8)!)
    exit(3)
}
var usedID = defaultInputID()
if let unit = input?.audioUnit {
    var cur = AudioDeviceID(0)
    var size = UInt32(MemoryLayout<AudioDeviceID>.size)
    if AudioUnitGetProperty(unit, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, 0, &cur, &size) == noErr, cur != 0 {
        usedID = cur
    }
}
// With voice processing the unit reports its own output device (for example "MacBook Pro Speakers" as the
// microphone), so name the microphone that was chosen, or the system default.
if useVP { usedID = micChosen?.id ?? defaultInputID() }
let used = inputDevices().first { $0.id == usedID }
let outFmt = playEngine.outputNode.inputFormat(forBus: 0)
send(UInt8(ascii: "I"), jsonString(["name": used?.name ?? "", "uid": used?.uid ?? "", "fallback": micFallback,
                                     "chosen": micChoice, "out_rate": Int(outFmt.sampleRate),
                                     "out_channels": Int(outFmt.channelCount), "echo_cancel": useVP, "guest": guest,
                                     "clean_voice": !useVP || cleanOutput, "speaker": deviceString(outID, kAudioObjectPropertyName),
                                     "private_speaker": outputIsPrivate(outID)]).data(using: .utf8)!)
send(UInt8(ascii: "R"), Data())

// Playback generation: bumped on flush so callbacks from dropped buffers are ignored.
var generation: UInt64 = 0
let genLock = NSLock()

while let header = readExact(5) {
    let type = header[0]
    let len = Int(header.subdata(in: 1..<5).withUnsafeBytes { $0.loadUnaligned(as: UInt32.self) }.littleEndian)
    guard let payload = len > 0 ? readExact(len) : Data() else { break }

    switch type {
    case UInt8(ascii: "P"):
        guard payload.count >= 4 else { continue }
        let idData = payload.subdata(in: 0..<4)
        let samples = payload.count / 4 - 1
        guard samples > 0,
              let pcm = AVAudioPCMBuffer(pcmFormat: playFormat, frameCapacity: AVAudioFrameCount(samples)) else { continue }
        pcm.frameLength = AVAudioFrameCount(samples)
        payload.withUnsafeBytes { raw in
            let src = raw.baseAddress!.advanced(by: 4).assumingMemoryBound(to: Float.self)
            pcm.floatChannelData![0].update(from: src, count: samples)
        }
        genLock.lock(); let gen = generation; genLock.unlock()
        player.scheduleBuffer(pcm, completionCallbackType: .dataPlayedBack) { _ in
            genLock.lock(); let current = generation; genLock.unlock()
            if gen == current { send(UInt8(ascii: "D"), idData) }
        }
        if !player.isPlaying { player.play() }
    case UInt8(ascii: "F"):
        genLock.lock(); generation += 1; genLock.unlock()
        player.stop()
        player.play()
    case UInt8(ascii: "O"):
        openBeside()
    case UInt8(ascii: "C"):
        closeBeside()
    case UInt8(ascii: "Q"):
        playEngine.stop()
        engine.stop()
        exit(0)
    default:
        continue
    }
}
engine.stop()
exit(0)
