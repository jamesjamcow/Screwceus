import AppKit
import ApplicationServices
import OverlayCore

/// Feeds key events into `DoubleTapDetector`.
///
/// The global monitor sees events while another app (Fusion) is active; it needs
/// Accessibility permission. The local monitor sees events while the overlay
/// panel is key. An event reaches exactly one of them, so nothing is counted twice.
@MainActor
final class HotkeyMonitor {
    var onDoubleTap: () -> Void = {}

    private var detector = DoubleTapDetector()
    private var globalMonitor: Any?
    private var localMonitor: Any?

    /// (Re)installs both monitors. Call again once Accessibility is granted:
    /// a global monitor installed before that never receives events.
    func start() {
        stop()
        globalMonitor = NSEvent.addGlobalMonitorForEvents(matching: [.flagsChanged, .keyDown]) { [weak self] event in
            let converted = Self.convert(event)
            MainActor.assumeIsolated { self?.feed(converted) }
        }
        localMonitor = NSEvent.addLocalMonitorForEvents(matching: [.flagsChanged, .keyDown]) { [weak self] event in
            let converted = Self.convert(event)
            MainActor.assumeIsolated { self?.feed(converted) }
            return event
        }
    }

    func stop() {
        if let globalMonitor { NSEvent.removeMonitor(globalMonitor) }
        if let localMonitor { NSEvent.removeMonitor(localMonitor) }
        globalMonitor = nil
        localMonitor = nil
        detector.reset()
    }

    private func feed(_ event: HotkeyEvent?) {
        guard let event else { return }
        if detector.handle(event) { onDoubleTap() }
    }

    nonisolated private static func convert(_ event: NSEvent) -> HotkeyEvent? {
        switch event.type {
        case .keyDown:
            return .keyDown(at: event.timestamp)
        case .flagsChanged:
            let flags = event.modifierFlags.intersection(.deviceIndependentFlagsMask)
            var set = ModifierSet()
            if flags.contains(.command) { set.insert(.command) }
            if flags.contains(.shift) { set.insert(.shift) }
            if flags.contains(.option) { set.insert(.option) }
            if flags.contains(.control) { set.insert(.control) }
            if flags.contains(.function) { set.insert(.function) }
            return .flagsChanged(set, at: event.timestamp)
        default:
            return nil
        }
    }
}

enum Accessibility {
    /// `AXIsProcessTrustedWithOptions`; with `prompt`, macOS shows its
    /// "would like to control this computer" dialog when not yet trusted.
    static func isTrusted(prompt: Bool) -> Bool {
        // The literal value of kAXTrustedCheckOptionPrompt; avoids touching the
        // imported global var under strict concurrency.
        let options = ["AXTrustedCheckOptionPrompt": prompt] as CFDictionary
        return AXIsProcessTrustedWithOptions(options)
    }

    static func openSettings() {
        if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility") {
            NSWorkspace.shared.open(url)
        }
    }
}
