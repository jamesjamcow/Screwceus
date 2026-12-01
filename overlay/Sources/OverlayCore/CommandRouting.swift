import Foundation

/// An intent that replaces the grammar preview for the current text: either a
/// suggestion accepted with Tab or an answer from Claude. Enter commits it.
public struct PendingIntent: Sendable, Hashable {
    public enum Origin: Sendable, Hashable { case suggestion, claude }

    public var origin: Origin
    public var intent: JSONValue
    public var summary: String?
    /// The text this intent answers; editing the text discards it.
    public var forText: String

    public init(origin: Origin, intent: JSONValue, summary: String?, forText: String) {
        self.origin = origin
        self.intent = intent
        self.summary = summary
        self.forText = forText
    }
}

/// Everything the router needs to decide what a key does.
public struct CommandFieldState: Sendable, Hashable {
    public var text: String
    /// The latest grammar preview, and the text it was computed for.
    public var preview: Preview?
    public var previewText: String?
    public var pending: PendingIntent?
    /// A commit or ask-claude request is in flight.
    public var isBusy: Bool

    public init(text: String = "", preview: Preview? = nil, previewText: String? = nil,
                pending: PendingIntent? = nil, isBusy: Bool = false) {
        self.text = text
        self.preview = preview
        self.previewText = previewText
        self.pending = pending
        self.isBusy = isBusy
    }

    public var trimmedText: String { text.trimmingCharacters(in: .whitespacesAndNewlines) }

    /// The preview only counts while it still describes the field's text.
    public var currentPreview: Preview? {
        guard let preview, previewText == trimmedText else { return nil }
        return preview
    }

    public var currentPending: PendingIntent? {
        guard let pending, pending.forText == trimmedText else { return nil }
        return pending
    }
}

public enum FieldKey: Sendable, Hashable {
    case enter, tab, escape
    /// ⌘Z
    case undo
    /// ⌘B
    case toggleTotals
}

public enum CommandAction: Sendable, Hashable {
    case none
    case commit(text: String, intent: JSONValue)
    case askClaude(text: String)
    /// Enter arrived before the debounced preview answered: preview now, then
    /// route Enter once more.
    case previewNow(text: String)
    case acceptSuggestion(PendingIntent)
    case hide
    /// ⌘Z on an empty field: `POST /overlay/undo`.
    case daemonUndo
    /// ⌘Z while the field has text: undo typing instead.
    case textUndo
    case toggleTotals
}

public enum KeyCommandRouter {
    public static func route(_ key: FieldKey, state: CommandFieldState) -> CommandAction {
        switch key {
        case .escape:
            return .hide
        case .toggleTotals:
            return .toggleTotals
        case .undo:
            return state.text.isEmpty ? .daemonUndo : .textUndo
        case .tab:
            guard !state.isBusy, state.currentPending == nil,
                  let suggestion = state.currentPreview?.suggestion else { return .none }
            return .acceptSuggestion(PendingIntent(origin: .suggestion, intent: suggestion.intent,
                                                   summary: suggestion.summary ?? suggestion.label,
                                                   forText: state.trimmedText))
        case .enter:
            let text = state.trimmedText
            guard !state.isBusy, !text.isEmpty else { return .none }
            if let pending = state.currentPending {
                return .commit(text: text, intent: pending.intent)
            }
            guard let preview = state.currentPreview else { return .previewNow(text: text) }
            if preview.ok, let intent = preview.intent {
                return .commit(text: text, intent: intent)
            }
            if preview.canAskClaude {
                return .askClaude(text: text)
            }
            return .none
        }
    }
}

// MARK: - Chip

/// What the chip under the command field shows. Derived purely from state.
/// A key and what pressing it does, drawn as a keycap ("↩ add").
public struct KeyHint: Sendable, Hashable {
    public var key: String
    public var label: String

    public init(_ key: String, _ label: String) {
        self.key = key
        self.label = label
    }
}

public struct PreviewChip: Sendable, Hashable {
    public enum Tone: Sendable, Hashable { case neutral, ok, warning, error, working }

    public var tone: Tone
    public var title: String
    public var details: [String]
    /// Keyboard hints, e.g. [↩ add, ⇥ did you mean M3×12?].
    public var hints: [KeyHint]

    /// The hints as one line, e.g. "↩ add · ⇥ use suggestion".
    public var hint: String? {
        hints.isEmpty ? nil : hints.map { "\($0.key) \($0.label)" }.joined(separator: " · ")
    }

    public init(tone: Tone, title: String, details: [String] = [], hints: [KeyHint] = []) {
        self.tone = tone
        self.title = title
        self.details = details
        self.hints = hints
    }

    /// Returns nil when there is nothing to show (empty field, no preview yet).
    public static func make(state: CommandFieldState, askingClaude: Bool, committing: Bool) -> PreviewChip? {
        if state.trimmedText.isEmpty { return nil }
        if askingClaude { return PreviewChip(tone: .working, title: "Asking Claude…") }
        if committing { return PreviewChip(tone: .working, title: "Saving…") }

        if let pending = state.currentPending {
            let who = pending.origin == .claude ? "From Claude" : "Suggestion"
            return PreviewChip(tone: .ok, title: pending.summary ?? "Ready",
                               details: [who], hints: [KeyHint("↩", "commit")])
        }
        guard let preview = state.currentPreview else { return nil }

        let warnings = preview.warnings.map(\.message)
        if preview.ok {
            var hints = [KeyHint("↩", "add")]
            if let suggestion = preview.suggestion { hints.append(KeyHint("⇥", suggestion.label)) }
            return PreviewChip(tone: warnings.isEmpty ? .ok : .warning,
                               title: preview.summary ?? "Ready", details: warnings, hints: hints)
        }

        var hints: [KeyHint] = []
        if let suggestion = preview.suggestion {
            hints.append(KeyHint("⇥", suggestion.label))
        } else if preview.canAskClaude {
            hints.append(KeyHint("↩", "ask Claude"))
        }
        return PreviewChip(tone: .error, title: preview.error ?? "Didn't understand that",
                           details: warnings, hints: hints)
    }
}

// MARK: - Display formatting

public enum OverlayFormat {
    /// "×3", or "×3 per body · 2 instances = 6" when the body's component has
    /// more than one instance.
    public static func quantity(_ line: BodyLine) -> String {
        guard line.instanceCount > 1 else { return "×\(line.quantity)" }
        return "×\(line.quantity) per body · \(line.instanceCount) instances = \(line.total)"
    }

    /// "Left motor bracket — Body1", or just the name when the component name is
    /// empty or identical.
    public static func bodyTitle(_ body: SelectedBody) -> String {
        let component = body.componentName.trimmingCharacters(in: .whitespaces)
        if component.isEmpty || component == body.name { return body.name }
        return "\(component) — \(body.name)"
    }

    /// "Left motor bracket: +3 M3×12 screw" → "+3 M3×12 screw" when the prefix
    /// names the selected body, which the overlay already shows.
    public static func resultMessage(_ message: String, selected: SelectedBody?) -> String {
        guard let selected, let colon = message.range(of: ": ") else { return message }
        let prefix = String(message[..<colon.lowerBound])
        let names = [selected.componentName, selected.name, bodyTitle(selected)]
        guard names.contains(prefix) else { return message }
        let rest = message[colon.upperBound...]
        return rest.isEmpty ? message : String(rest)
    }

    /// "did you mean M3×12?" → "M3×12?". Other labels pass through unchanged.
    public static func shortSuggestion(_ label: String) -> String {
        let prefix = "did you mean "
        guard label.lowercased().hasPrefix(prefix) else { return label }
        return String(label.dropFirst(prefix.count))
    }

    public static func pendingWrites(_ count: Int) -> String {
        count == 1 ? "1 pending write" : "\(count) pending writes"
    }
}
