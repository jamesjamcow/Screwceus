import Foundation

// Wire models for the daemon overlay API (docs/contracts.md section 3).
//
// Every type uses explicit CodingKeys instead of a snake-case key strategy, because
// a key strategy would also rewrite the keys inside `JSONValue` intents.
// Decoding is lenient where it costs nothing: missing arrays decode as empty and
// unknown enum strings decode as `.unknown`, so a newer daemon does not blank the UI.

// MARK: - Lenient helpers

/// A string enum that decodes unknown values as `unknownCase` instead of failing.
public protocol LenientStringEnum: RawRepresentable, Codable, Sendable, Hashable where RawValue == String {
    static var unknownCase: Self { get }
}

extension LenientStringEnum {
    public init(from decoder: any Decoder) throws {
        let raw = try decoder.singleValueContainer().decode(String.self)
        self = Self(rawValue: raw) ?? Self.unknownCase
    }
}

extension KeyedDecodingContainer {
    /// Decodes an array, treating a missing key or `null` as empty.
    func decodeArray<T: Decodable>(_ type: [T].Type, forKey key: Key) throws -> [T] {
        try decodeIfPresent(type, forKey: key) ?? []
    }
}

// MARK: - Shared shapes

public struct HoleGroup: Codable, Sendable, Hashable {
    public var diameterMm: Double
    public var count: Int

    public init(diameterMm: Double, count: Int) {
        self.diameterMm = diameterMm
        self.count = count
    }

    enum CodingKeys: String, CodingKey {
        case diameterMm = "diameter_mm"
        case count
    }
}

public struct DocumentInfo: Codable, Sendable, Hashable {
    public var cadSystem: String?
    /// `nil` while the document is unsaved; commits need a saved document.
    public var documentId: String?
    public var name: String
    public var timelineAtEnd: Bool?

    enum CodingKeys: String, CodingKey {
        case cadSystem = "cad_system"
        case documentId = "document_id"
        case name
        case timelineAtEnd = "timeline_at_end"
    }
}

public struct ProjectRef: Codable, Sendable, Hashable {
    public var id: Int
    public var name: String

    public init(id: Int, name: String) {
        self.id = id
        self.name = name
    }
}

// MARK: - OverlayContext

public enum BackendState: String, LenientStringEnum {
    case ok, offline, unauthenticated, unknown
    public static var unknownCase: Self { .unknown }
}

public enum FusionState: String, LenientStringEnum {
    case ok, unavailable, busy, unknown
    public static var unknownCase: Self { .unknown }
}

public struct ServiceStatus: Codable, Sendable, Hashable {
    public var backend: BackendState
    public var fusion: FusionState
    public var pendingWrites: Int

    public init(backend: BackendState, fusion: FusionState, pendingWrites: Int) {
        self.backend = backend
        self.fusion = fusion
        self.pendingWrites = pendingWrites
    }

    enum CodingKeys: String, CodingKey {
        case backend, fusion
        case pendingWrites = "pending_writes"
    }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        backend = try c.decode(BackendState.self, forKey: .backend)
        fusion = try c.decode(FusionState.self, forKey: .fusion)
        pendingWrites = try c.decodeIfPresent(Int.self, forKey: .pendingWrites) ?? 0
    }
}

public enum SelectionKind: String, LenientStringEnum {
    case none, body, multiple, external, unknown
    public static var unknownCase: Self { .unknown }
}

public enum BodyStatus: String, LenientStringEnum {
    case live, untracked, missing, retired, unknown
    public static var unknownCase: Self { .unknown }
}

public struct DriftFix: Codable, Sendable, Hashable {
    public var label: String
    public var intent: JSONValue
}

public struct BodyLine: Codable, Sendable, Hashable, Identifiable {
    public var specKey: String
    public var label: String
    public var quantity: Int
    public var instanceCount: Int
    public var total: Int
    public var drift: String?
    public var driftFix: DriftFix?

    public var id: String { specKey }

    public init(specKey: String, label: String, quantity: Int, instanceCount: Int, total: Int,
                drift: String? = nil, driftFix: DriftFix? = nil) {
        self.specKey = specKey
        self.label = label
        self.quantity = quantity
        self.instanceCount = instanceCount
        self.total = total
        self.drift = drift
        self.driftFix = driftFix
    }

    enum CodingKeys: String, CodingKey {
        case specKey = "spec_key"
        case label, quantity
        case instanceCount = "instance_count"
        case total, drift
        case driftFix = "drift_fix"
    }
}

public struct SelectedBody: Codable, Sendable, Hashable {
    public var token: String?
    public var anchor: String?
    public var name: String
    public var componentName: String
    public var instanceCount: Int
    public var holes: [HoleGroup]
    public var status: BodyStatus
    public var lines: [BodyLine]

    enum CodingKeys: String, CodingKey {
        case token, anchor, name
        case componentName = "component_name"
        case instanceCount = "instance_count"
        case holes, status, lines
    }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        token = try c.decodeIfPresent(String.self, forKey: .token)
        anchor = try c.decodeIfPresent(String.self, forKey: .anchor)
        name = try c.decode(String.self, forKey: .name)
        componentName = try c.decodeIfPresent(String.self, forKey: .componentName) ?? ""
        instanceCount = try c.decodeIfPresent(Int.self, forKey: .instanceCount) ?? 1
        holes = try c.decodeArray([HoleGroup].self, forKey: .holes)
        status = try c.decodeIfPresent(BodyStatus.self, forKey: .status) ?? .untracked
        lines = try c.decodeArray([BodyLine].self, forKey: .lines)
    }
}

public struct Selection: Codable, Sendable, Hashable {
    public var kind: SelectionKind
    public var body: SelectedBody?
}

public enum IssueKind: String, LenientStringEnum {
    case missing, duplicate, similar, unknown
    public static var unknownCase: Self { .unknown }
}

public struct IssueAction: Codable, Sendable, Hashable {
    /// `relink`, `copy`, `fresh`, `retire` or `dismiss`. Kept as a string: the
    /// overlay only echoes it back to `POST /overlay/issue`.
    public var action: String
    public var label: String
    public var token: String?
}

public struct Issue: Codable, Sendable, Hashable, Identifiable {
    public var id: String
    public var kind: IssueKind
    public var message: String
    public var anchor: String?
    public var actions: [IssueAction]

    enum CodingKeys: String, CodingKey {
        case id, kind, message, anchor, actions
    }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        kind = try c.decode(IssueKind.self, forKey: .kind)
        message = try c.decode(String.self, forKey: .message)
        anchor = try c.decodeIfPresent(String.self, forKey: .anchor)
        actions = try c.decodeArray([IssueAction].self, forKey: .actions)
    }
}

public struct BomTotal: Codable, Sendable, Hashable, Identifiable {
    public var specKey: String
    public var label: String
    public var total: Int

    public var id: String { specKey }

    enum CodingKeys: String, CodingKey {
        case specKey = "spec_key"
        case label, total
    }
}

public struct OverlayContext: Codable, Sendable, Hashable {
    public var service: ServiceStatus
    public var document: DocumentInfo?
    public var project: ProjectRef?
    public var selection: Selection
    public var issues: [Issue]
    public var bom: [BomTotal]

    enum CodingKeys: String, CodingKey {
        case service, document, project, selection, issues, bom
    }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        service = try c.decode(ServiceStatus.self, forKey: .service)
        document = try c.decodeIfPresent(DocumentInfo.self, forKey: .document)
        project = try c.decodeIfPresent(ProjectRef.self, forKey: .project)
        selection = try c.decodeIfPresent(Selection.self, forKey: .selection) ?? Selection(kind: .none, body: nil)
        issues = try c.decodeArray([Issue].self, forKey: .issues)
        bom = try c.decodeArray([BomTotal].self, forKey: .bom)
    }
}

// MARK: - Preview / ActionResult

public enum PreviewSource: String, LenientStringEnum {
    case grammar, claude, unknown
    public static var unknownCase: Self { .unknown }
}

public struct PreviewWarning: Codable, Sendable, Hashable {
    public var code: String
    public var message: String

    public init(code: String, message: String) {
        self.code = code
        self.message = message
    }
}

public struct Suggestion: Codable, Sendable, Hashable {
    public var label: String
    public var intent: JSONValue
    public var summary: String?
}

public struct Preview: Codable, Sendable, Hashable {
    public var ok: Bool
    public var source: PreviewSource?
    public var intent: JSONValue?
    public var summary: String?
    public var warnings: [PreviewWarning]
    public var suggestion: Suggestion?
    public var error: String?
    public var canAskClaude: Bool

    public init(ok: Bool, source: PreviewSource? = nil, intent: JSONValue? = nil, summary: String? = nil,
                warnings: [PreviewWarning] = [], suggestion: Suggestion? = nil, error: String? = nil,
                canAskClaude: Bool = false) {
        self.ok = ok
        self.source = source
        self.intent = intent
        self.summary = summary
        self.warnings = warnings
        self.suggestion = suggestion
        self.error = error
        self.canAskClaude = canAskClaude
    }

    enum CodingKeys: String, CodingKey {
        case ok, source, intent, summary, warnings, suggestion, error
        case canAskClaude = "can_ask_claude"
    }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        ok = try c.decode(Bool.self, forKey: .ok)
        source = try c.decodeIfPresent(PreviewSource.self, forKey: .source)
        // `intent: null` decodes as nil, not `.null`.
        let rawIntent = try c.decodeIfPresent(JSONValue.self, forKey: .intent)
        intent = rawIntent == .null ? nil : rawIntent
        summary = try c.decodeIfPresent(String.self, forKey: .summary)
        warnings = try c.decodeArray([PreviewWarning].self, forKey: .warnings)
        suggestion = try c.decodeIfPresent(Suggestion.self, forKey: .suggestion)
        error = try c.decodeIfPresent(String.self, forKey: .error)
        canAskClaude = try c.decodeIfPresent(Bool.self, forKey: .canAskClaude) ?? false
    }
}

public struct ActionResult: Codable, Sendable, Hashable {
    public var ok: Bool
    public var message: String
    public var pending: Bool
    /// Required by the contract; optional here so a failed action that omits it
    /// still shows its message.
    public var context: OverlayContext?

    enum CodingKeys: String, CodingKey {
        case ok, message, pending, context
    }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        ok = try c.decode(Bool.self, forKey: .ok)
        message = try c.decodeIfPresent(String.self, forKey: .message) ?? ""
        pending = try c.decodeIfPresent(Bool.self, forKey: .pending) ?? false
        context = try c.decodeIfPresent(OverlayContext.self, forKey: .context)
    }
}

public struct LoginStart: Codable, Sendable, Hashable {
    public var verificationUriComplete: String
    public var userCode: String

    enum CodingKeys: String, CodingKey {
        case verificationUriComplete = "verification_uri_complete"
        case userCode = "user_code"
    }
}

public struct HealthResponse: Codable, Sendable, Hashable {
    public var ok: Bool
}

// MARK: - Request bodies

public struct TextRequest: Encodable, Sendable {
    public var text: String

    public init(text: String) { self.text = text }
}

public struct CommitRequest: Encodable, Sendable {
    public var text: String
    public var intent: JSONValue
    /// When set, the daemon refuses the commit unless the selected body still carries this anchor.
    public var anchor: String?

    public init(text: String, intent: JSONValue, anchor: String? = nil) {
        self.text = text
        self.intent = intent
        self.anchor = anchor
    }
}

public struct IssueRequest: Encodable, Sendable {
    public var issueId: String
    public var action: String
    public var token: String?

    public init(issueId: String, action: String, token: String?) {
        self.issueId = issueId
        self.action = action
        self.token = token
    }

    enum CodingKeys: String, CodingKey {
        case issueId = "issue_id"
        case action, token
    }

    public func encode(to encoder: any Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(issueId, forKey: .issueId)
        try c.encode(action, forKey: .action)
        try c.encode(token, forKey: .token) // explicit null, as in the contract
    }
}
