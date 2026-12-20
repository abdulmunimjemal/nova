import Foundation

/// The line protocol of novakit/ui/control.py: one JSON object per line, one reply per line, over a Unix
/// socket only this user can open.
nonisolated enum LocalSocket {
    private static let maxLine = 64 * 1024

    /// Send one command. Blocks for up to `timeout` seconds, so call it off the main thread.
    static func send(_ command: JSONValue, to path: String, timeout: Double = 2) -> JSONValue? {
        guard let fd = connect(path) else { return nil }
        defer { close(fd) }
        var limit = timeval(tv_sec: Int(timeout), tv_usec: 0)
        setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &limit, socklen_t(MemoryLayout<timeval>.size))
        guard write(command, to: fd) else { return nil }
        var reader = LineReader(fd: fd, limit: maxLine * 4)
        return reader.next().flatMap { try? JSONDecoder().decode(JSONValue.self, from: $0) }
    }

    static func connect(_ path: String) -> Int32? {
        withAddress(path) { address, size in
            let fd = socket(AF_UNIX, SOCK_STREAM, 0)
            guard fd >= 0 else { return nil }
            var on: Int32 = 1
            setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &on, socklen_t(MemoryLayout<Int32>.size))
            if Darwin.connect(fd, address, size) == 0 { return fd }
            close(fd)
            return nil
        }
    }

    static func write(_ value: JSONValue, to fd: Int32) -> Bool {
        guard var data = try? JSONEncoder().encode(value) else { return false }
        data.append(0x0A)
        return data.withUnsafeBytes { bytes in
            var sent = 0
            while sent < bytes.count {
                let n = Darwin.write(fd, bytes.baseAddress! + sent, bytes.count - sent)
                if n <= 0 { return false }
                sent += n
            }
            return true
        }
    }

    static func withAddress<R>(_ path: String, _ body: (UnsafePointer<sockaddr>, socklen_t) -> R?) -> R? {
        var address = sockaddr_un()
        address.sun_family = sa_family_t(AF_UNIX)
        let bytes = Array(path.utf8)
        guard bytes.count < MemoryLayout.size(ofValue: address.sun_path) else { return nil }
        withUnsafeMutableBytes(of: &address.sun_path) { $0.copyBytes(from: bytes) }
        return withUnsafePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { body($0, socklen_t(MemoryLayout<sockaddr_un>.size)) }
        }
    }
}

/// Newline-separated chunks from a file descriptor (a socket or stdin).
nonisolated struct LineReader {
    let fd: Int32
    var limit = 256 * 1024
    private var buffer = Data()

    init(fd: Int32, limit: Int = 256 * 1024) {
        self.fd = fd
        self.limit = limit
    }

    /// The next line, or nil at the end, on an error, or when a line is too long.
    mutating func next() -> Data? {
        var chunk = [UInt8](repeating: 0, count: 8192)
        while true {
            if let end = buffer.firstIndex(of: 0x0A) {
                let line = Data(buffer[buffer.startIndex..<end])
                buffer = Data(buffer[buffer.index(after: end)...])
                return line
            }
            if buffer.count > limit { return nil }
            let n = read(fd, &chunk, chunk.count)
            if n < 0, errno == EINTR { continue }
            if n <= 0 { return nil }
            buffer.append(contentsOf: chunk[0..<n])
        }
    }
}

/// Answers commands on a socket. `answer` runs on a background thread and must return at once.
nonisolated final class SocketServer: @unchecked Sendable {
    private let path: String
    private let answer: @Sendable (JSONValue) -> JSONValue
    private let lock = NSLock()
    private var listener: Int32 = -1

    init(path: String, answer: @escaping @Sendable (JSONValue) -> JSONValue) {
        self.path = path
        self.answer = answer
    }

    /// Take the socket over. A copy of the app that still answers there is asked to quit first.
    func start() -> Bool {
        if LocalSocket.send(["cmd": "quit"], to: path) != nil {
            for _ in 0..<30 {
                guard let fd = LocalSocket.connect(path) else { break }
                close(fd)
                usleep(100_000)
            }
        }
        unlink(path)
        let fd = socket(AF_UNIX, SOCK_STREAM, 0)
        guard fd >= 0 else { return false }
        let oldMask = umask(0o177)
        let bound = LocalSocket.withAddress(path) { bind(fd, $0, $1) == 0 ? true : nil } ?? false
        umask(oldMask)
        guard bound, chmod(path, 0o600) == 0, listen(fd, 16) == 0 else { close(fd); return false }
        lock.withLock { listener = fd }
        Thread.detachNewThread { [self] in accept(on: fd) }
        return true
    }

    /// Unlink before closing: a newer copy waits for the connection to fail, then makes its own file.
    func stop() {
        lock.withLock {
            guard listener >= 0 else { return }
            unlink(path)
            close(listener)
            listener = -1
        }
    }

    private func accept(on fd: Int32) {
        while true {
            let client = Darwin.accept(fd, nil, nil)
            if client < 0 {
                if errno == EINTR { continue }
                return
            }
            var on: Int32 = 1
            setsockopt(client, SOL_SOCKET, SO_NOSIGPIPE, &on, socklen_t(MemoryLayout<Int32>.size))
            Thread.detachNewThread { [answer] in
                defer { close(client) }
                var reader = LineReader(fd: client, limit: 64 * 1024)
                while let line = reader.next() {
                    let command = try? JSONDecoder().decode(JSONValue.self, from: line)
                    let reply = command.map(answer) ?? ["ok": false, "error": "That was not valid JSON."]
                    guard LocalSocket.write(reply, to: client) else { return }
                }
            }
        }
    }
}
