import Foundation

nonisolated enum APIError: LocalizedError, Equatable {
    case offline
    case refused(String)

    var errorDescription: String? {
        switch self {
        case .offline: "Nova is not running."
        case .refused(let why): why
        }
    }
}

/// The engine's local HTTP API (novakit/ui/README.md). It only ever talks to 127.0.0.1.
nonisolated final class API: Sendable {
    let folder: DataFolder
    private let session: URLSession

    init(folder: DataFolder) {
        self.folder = folder
        let config = URLSessionConfiguration.ephemeral
        config.httpShouldSetCookies = false
        config.urlCache = nil
        config.connectionProxyDictionary = [:]
        config.timeoutIntervalForResource = 300
        session = URLSession(configuration: config)
    }

    func get<T: Decodable & Sendable>(_ path: String, _ query: [String: String] = [:],
                                      timeout: TimeInterval = 15) async throws -> T {
        try await call("GET", path, query: query, body: nil, timeout: timeout)
    }

    @discardableResult
    func send<T: Decodable & Sendable>(_ method: String, _ path: String, _ body: JSONValue = [:],
                                       timeout: TimeInterval = 15) async throws -> T {
        try await call(method, path, query: [:], body: body, timeout: timeout)
    }

    private func call<T: Decodable & Sendable>(_ method: String, _ path: String, query: [String: String],
                                               body: JSONValue?, timeout: TimeInterval) async throws -> T {
        guard let (port, token) = folder.connection() else { throw APIError.offline }
        guard let url = Self.url(port: port, path: path, query: query)
        else { throw APIError.refused("That cannot be opened.") }
        var request = URLRequest(url: url, timeoutInterval: timeout)
        request.httpMethod = method
        request.setValue(token, forHTTPHeaderField: "X-Nova-Token")
        if let body {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = try JSONEncoder().encode(body)
        }
        let data: Data, response: URLResponse
        do { (data, response) = try await session.data(for: request) }
        catch is CancellationError { throw CancellationError() }
        catch let error as URLError where error.code == .cancelled { throw CancellationError() }
        catch { throw APIError.offline }
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        // 401: another engine has started and written a new token; the next call reads it.
        if status == 401 { throw APIError.offline }
        guard (200..<300).contains(status) else {
            let reply = try? Self.decoder.decode(Reply.self, from: data)
            throw APIError.refused(reply?.error ?? "Something went wrong.")
        }
        do { return try Self.decoder.decode(T.self, from: data) }
        catch { throw APIError.refused("Nova sent something this app could not read.") }
    }

    /// `path` is everything after /api/, one component per slash; names are escaped.
    static func url(port: Int, path: String, query: [String: String]) -> URL? {
        var parts = URLComponents()
        parts.scheme = "http"
        parts.host = "127.0.0.1"
        parts.port = port
        parts.path = "/api/" + path
        if !query.isEmpty {
            parts.queryItems = query.sorted { $0.key < $1.key }.map { URLQueryItem(name: $0.key, value: $0.value) }
            // URLComponents leaves "+" alone, which the server would read as a space.
            parts.percentEncodedQuery = parts.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
        }
        return parts.url
    }

    static var decoder: JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }
}
