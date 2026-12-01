import Foundation
import os

// MARK: - Errors

public enum DaemonError: Error, Sendable, Equatable {
    /// Nothing listens on the daemon port (or the connection dropped).
    case unreachable
    /// `daemon.key` does not exist yet. The daemon writes it on start.
    case keyMissing
    /// 401 even after re-reading the key file.
    case unauthorized
    case timeout
    case http(status: Int, message: String)
    case decoding(String)

    /// True when the UI should show the "daemon isn't running" state.
    public var meansDaemonDown: Bool {
        switch self {
        case .unreachable, .keyMissing: return true
        default: return false
        }
    }

    public var userMessage: String {
        switch self {
        case .unreachable: return "Screwceus daemon isn't running"
        case .keyMissing: return "Screwceus daemon isn't running (no daemon.key yet)"
        case .unauthorized: return "Daemon rejected the key in daemon.key"
        case .timeout: return "Daemon took too long to answer"
        case .http(let status, let message): return message.isEmpty ? "Daemon error \(status)" : message
        case .decoding(let detail): return "Unexpected daemon response: \(detail)"
        }
    }
}

// MARK: - Key provider

public protocol DaemonKeyProvider: Sendable {
    /// The current key, or nil when none exists. `reload` forces a re-read.
    func key(reload: Bool) -> String?
}

/// Reads `~/Library/Application Support/Screwceus/daemon.key`, caching the value
/// until a 401 asks for a re-read.
public final class FileDaemonKeyProvider: DaemonKeyProvider {
    public let url: URL
    private let cache = OSAllocatedUnfairLock<String?>(initialState: nil)

    public init(url: URL = FileDaemonKeyProvider.defaultURL) {
        self.url = url
    }

    public static var defaultURL: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/Screwceus/daemon.key")
    }

    public func key(reload: Bool) -> String? {
        if !reload, let cached = cache.withLock({ $0 }) { return cached }
        let fresh = (try? String(contentsOf: url, encoding: .utf8))?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let value = (fresh?.isEmpty ?? true) ? nil : fresh
        cache.withLock { $0 = value }
        return value
    }
}

public struct StaticKeyProvider: DaemonKeyProvider {
    public var value: String?
    public init(_ value: String?) { self.value = value }
    public func key(reload: Bool) -> String? { value }
}

// MARK: - Transport

public protocol HTTPTransport: Sendable {
    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse)
}

public struct URLSessionTransport: HTTPTransport {
    public let session: URLSession

    public init(session: URLSession = URLSessionTransport.makeSession()) {
        self.session = session
    }

    public static func makeSession() -> URLSession {
        let config = URLSessionConfiguration.ephemeral
        config.waitsForConnectivity = false
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        config.urlCache = nil
        config.httpMaximumConnectionsPerHost = 4
        return URLSession(configuration: config)
    }

    public func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse else {
            throw DaemonError.decoding("non-HTTP response")
        }
        return (data, http)
    }
}

// MARK: - Client

/// Async client for the daemon overlay API (contracts.md section 3).
public struct DaemonClient: Sendable {
    public static let defaultBaseURL = URL(string: "http://127.0.0.1:47820")!

    public enum Timeout {
        public static let health: TimeInterval = 1.5
        public static let preview: TimeInterval = 1.5
        public static let context: TimeInterval = 4
        public static let commit: TimeInterval = 10
        public static let askClaude: TimeInterval = 70
    }

    public let baseURL: URL
    public let transport: any HTTPTransport
    public let keyProvider: any DaemonKeyProvider

    public init(baseURL: URL = DaemonClient.defaultBaseURL,
                transport: any HTTPTransport = URLSessionTransport(),
                keyProvider: any DaemonKeyProvider = FileDaemonKeyProvider()) {
        self.baseURL = baseURL
        self.transport = transport
        self.keyProvider = keyProvider
    }

    // MARK: Routes

    /// `GET /healthz` (no key). True when the daemon answers `{"ok": true}`.
    public func health() async -> Bool {
        do {
            let result: HealthResponse = try await send("GET", "/healthz", timeout: Timeout.health, authenticated: false)
            return result.ok
        } catch {
            return false
        }
    }

    public func context(cached: Bool) async throws -> OverlayContext {
        try await send("GET", "/overlay/context", query: cached ? [URLQueryItem(name: "cached", value: "1")] : [],
                       timeout: Timeout.context)
    }

    public func preview(text: String) async throws -> Preview {
        try await send("POST", "/overlay/preview", body: TextRequest(text: text), timeout: Timeout.preview)
    }

    public func askClaude(text: String) async throws -> Preview {
        try await send("POST", "/overlay/ask-claude", body: TextRequest(text: text), timeout: Timeout.askClaude)
    }

    public func commit(text: String, intent: JSONValue, anchor: String? = nil) async throws -> ActionResult {
        try await send("POST", "/overlay/commit", body: CommitRequest(text: text, intent: intent, anchor: anchor),
                       timeout: Timeout.commit)
    }

    public func undo() async throws -> ActionResult {
        try await send("POST", "/overlay/undo", body: JSONValue.object([:]), timeout: Timeout.commit)
    }

    public func resolveIssue(id: String, action: String, token: String?) async throws -> ActionResult {
        try await send("POST", "/overlay/issue", body: IssueRequest(issueId: id, action: action, token: token),
                       timeout: Timeout.commit)
    }

    public func login() async throws -> LoginStart {
        try await send("POST", "/overlay/login", body: JSONValue.object([:]), timeout: Timeout.commit)
    }

    // MARK: Plumbing

    func makeRequest(_ method: String, _ path: String, query: [URLQueryItem], body: Data?,
                     timeout: TimeInterval, key: String?) -> URLRequest {
        var components = URLComponents(url: baseURL.appendingPathComponent(path), resolvingAgainstBaseURL: false)!
        if !query.isEmpty { components.queryItems = query }
        var request = URLRequest(url: components.url!, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeout)
        request.httpMethod = method
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let body {
            request.httpBody = body
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        if let key { request.setValue(key, forHTTPHeaderField: "X-Daemon-Key") }
        return request
    }

    func send<Response: Decodable>(_ method: String, _ path: String, query: [URLQueryItem] = [],
                                   timeout: TimeInterval, authenticated: Bool = true) async throws -> Response {
        try await send(method, path, query: query, bodyData: nil, timeout: timeout, authenticated: authenticated)
    }

    func send<Body: Encodable, Response: Decodable>(_ method: String, _ path: String, query: [URLQueryItem] = [],
                                                    body: Body, timeout: TimeInterval) async throws -> Response {
        let data: Data
        do {
            data = try JSONEncoder().encode(body)
        } catch {
            throw DaemonError.decoding("could not encode request: \(error)")
        }
        return try await send(method, path, query: query, bodyData: data, timeout: timeout, authenticated: true)
    }

    private func send<Response: Decodable>(_ method: String, _ path: String, query: [URLQueryItem], bodyData: Data?,
                                           timeout: TimeInterval, authenticated: Bool) async throws -> Response {
        var key: String? = nil
        if authenticated {
            key = keyProvider.key(reload: false) ?? keyProvider.key(reload: true)
            guard key != nil else { throw DaemonError.keyMissing }
        }

        var (data, response) = try await perform(makeRequest(method, path, query: query, body: bodyData,
                                                             timeout: timeout, key: key))
        if response.statusCode == 401 && authenticated {
            // The daemon may have regenerated its key since we cached it.
            guard let fresh = keyProvider.key(reload: true) else { throw DaemonError.keyMissing }
            (data, response) = try await perform(makeRequest(method, path, query: query, body: bodyData,
                                                             timeout: timeout, key: fresh))
            if response.statusCode == 401 { throw DaemonError.unauthorized }
        }

        guard (200..<300).contains(response.statusCode) else {
            throw DaemonError.http(status: response.statusCode, message: Self.errorMessage(from: data))
        }
        do {
            return try JSONDecoder().decode(Response.self, from: data)
        } catch {
            throw DaemonError.decoding(Self.describe(error))
        }
    }

    private func perform(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        do {
            return try await transport.send(request)
        } catch let error as URLError {
            switch error.code {
            case .cancelled:
                throw CancellationError()
            case .timedOut:
                throw DaemonError.timeout
            case .cannotConnectToHost, .networkConnectionLost, .cannotFindHost, .notConnectedToInternet,
                 .resourceUnavailable, .badServerResponse:
                throw DaemonError.unreachable
            default:
                throw DaemonError.unreachable
            }
        }
    }

    /// Pulls a readable message out of an error body: `{"error": ...}`, FastAPI's
    /// `{"detail": ...}`, or `{"message": ...}`.
    static func errorMessage(from data: Data) -> String {
        guard let value = try? JSONDecoder().decode(JSONValue.self, from: data) else {
            return String(data: data.prefix(200), encoding: .utf8) ?? ""
        }
        for key in ["error", "detail", "message"] {
            if let text = value[key]?.stringValue { return text }
        }
        if case .array(let items)? = value["detail"], let first = items.first, let msg = first["msg"]?.stringValue {
            return msg
        }
        return ""
    }

    static func describe(_ error: any Error) -> String {
        guard let decoding = error as? DecodingError else { return String(describing: error) }
        switch decoding {
        case .keyNotFound(let key, let ctx):
            return "missing \(Self.path(ctx.codingPath + [key]))"
        case .typeMismatch(_, let ctx), .valueNotFound(_, let ctx), .dataCorrupted(let ctx):
            return "bad value at \(Self.path(ctx.codingPath)): \(ctx.debugDescription)"
        @unknown default:
            return String(describing: decoding)
        }
    }

    private static func path(_ keys: [any CodingKey]) -> String {
        keys.map { $0.intValue.map { "[\($0)]" } ?? $0.stringValue }.joined(separator: ".")
    }
}
