import Foundation

/// The modifier keys the detector cares about. The app maps `NSEvent.ModifierFlags`
/// onto this; Caps Lock is deliberately left out so it never blocks a double tap.
public struct ModifierSet: OptionSet, Sendable, Hashable {
    public let rawValue: UInt8
    public init(rawValue: UInt8) { self.rawValue = rawValue }

    public static let command = ModifierSet(rawValue: 1 << 0)
    public static let shift = ModifierSet(rawValue: 1 << 1)
    public static let option = ModifierSet(rawValue: 1 << 2)
    public static let control = ModifierSet(rawValue: 1 << 3)
    public static let function = ModifierSet(rawValue: 1 << 4)
}

public enum HotkeyEvent: Sendable, Equatable {
    /// A `.flagsChanged` event with the modifiers held *after* the change.
    case flagsChanged(ModifierSet, at: TimeInterval)
    /// Any `.keyDown` (a non-modifier key).
    case keyDown(at: TimeInterval)
}

/// Detects a double tap of ⌘: press, release, press, release, with nothing else
/// in between.
///
/// Rules:
/// - Each press (⌘ down → ⌘ up) lasts at most `maxPressDuration`.
/// - The second press starts at most `maxGap` after the first release.
/// - ⌘ must be the only modifier held. Any other modifier or any key press during
///   the sequence poisons it until every modifier is released, so ⌘⇧ or ⌘C never
///   count, even if the extra key is let go first.
/// - The tap fires on the second release.
///
/// Pure value type: feed it synthetic timestamps to test it.
public struct DoubleTapDetector: Sendable {
    public var maxPressDuration: TimeInterval
    public var maxGap: TimeInterval

    enum State: Sendable, Equatable {
        case idle
        case firstDown(TimeInterval)
        case firstUp(TimeInterval)
        case secondDown(TimeInterval)
        /// Something invalid happened; wait for all modifiers to be released.
        case poisoned
    }

    private(set) var state: State = .idle

    public init(maxPressDuration: TimeInterval = 0.3, maxGap: TimeInterval = 0.35) {
        self.maxPressDuration = maxPressDuration
        self.maxGap = maxGap
    }

    public mutating func reset() { state = .idle }

    /// Feeds one event. Returns true when it completes a double tap.
    public mutating func handle(_ event: HotkeyEvent) -> Bool {
        switch event {
        case .keyDown:
            // A typed key: poison if a modifier is down, else just start over.
            switch state {
            case .firstDown, .secondDown, .poisoned: state = .poisoned
            case .idle, .firstUp: state = .idle
            }
            return false

        case .flagsChanged(let modifiers, let time):
            if modifiers.isEmpty {
                return release(at: time)
            }
            if modifiers == .command {
                commandDown(at: time)
                return false
            }
            // Another modifier is held (alone or with ⌘).
            state = .poisoned
            return false
        }
    }

    private mutating func commandDown(at time: TimeInterval) {
        switch state {
        case .idle:
            state = .firstDown(time)
        case .firstUp(let releasedAt):
            state = (time - releasedAt) <= maxGap ? .secondDown(time) : .firstDown(time)
        case .firstDown, .secondDown:
            break // e.g. the second ⌘ key joining; flags are unchanged
        case .poisoned:
            break // another modifier was released while ⌘ stays held
        }
    }

    private mutating func release(at time: TimeInterval) -> Bool {
        switch state {
        case .firstDown(let pressedAt):
            state = (time - pressedAt) <= maxPressDuration ? .firstUp(time) : .idle
            return false
        case .secondDown(let pressedAt):
            state = .idle
            return (time - pressedAt) <= maxPressDuration
        case .idle, .firstUp, .poisoned:
            state = .idle
            return false
        }
    }
}
