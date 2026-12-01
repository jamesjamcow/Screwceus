import AppKit
import SwiftUI

/// A floating panel that takes keyboard focus without activating the app, so
/// Fusion 360 stays the active app and keeps its selection.
final class OverlayPanel: NSPanel {
    /// Handles ⌘-key shortcuts (lowercased key). Return true to consume.
    var commandKeyHandler: ((String) -> Bool)?
    var onCancel: (() -> Void)?

    init() {
        super.init(contentRect: NSRect(x: 0, y: 0, width: OverlayLayout.width, height: 200),
                   styleMask: [.nonactivatingPanel, .borderless],
                   backing: .buffered, defer: false)
        level = .floating
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        becomesKeyOnlyIfNeeded = false
        hidesOnDeactivate = false
        isFloatingPanel = true
        isReleasedWhenClosed = false
        isMovableByWindowBackground = false // the header has an explicit drag area
        backgroundColor = .clear
        isOpaque = false
        hasShadow = true
        animationBehavior = .utilityWindow
    }

    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }

    override func cancelOperation(_ sender: Any?) {
        onCancel?()
    }

    /// An accessory app has no Edit menu, so wire the standard editing shortcuts
    /// by hand, after giving the overlay's own shortcuts (⌘Z, ⌘B) first refusal.
    override func performKeyEquivalent(with event: NSEvent) -> Bool {
        guard event.type == .keyDown, let key = event.charactersIgnoringModifiers?.lowercased() else {
            return super.performKeyEquivalent(with: event)
        }
        let flags = event.modifierFlags.intersection([.command, .shift, .option, .control])
        if flags == .command, commandKeyHandler?(key) == true { return true }

        let selector: Selector? = switch (flags, key) {
        case (.command, "x"): #selector(NSText.cut(_:))
        case (.command, "c"): #selector(NSText.copy(_:))
        case (.command, "v"): #selector(NSText.paste(_:))
        case (.command, "a"): #selector(NSText.selectAll(_:))
        case (.command, "z"): Selector(("undo:"))
        case ([.command, .shift], "z"): Selector(("redo:"))
        case (.command, "w"), (.command, "."): #selector(NSResponder.cancelOperation(_:))
        default: nil
        }
        if let selector, NSApp.sendAction(selector, to: nil, from: self) { return true }
        return super.performKeyEquivalent(with: event)
    }
}

enum OverlayLayout {
    static let width: CGFloat = 600
}

/// Owns the panel: show/hide, sizing to the SwiftUI content, and remembering
/// where the user dragged it.
@MainActor
final class OverlayPanelController: NSObject, NSWindowDelegate {
    let panel = OverlayPanel()
    let model: OverlayModel
    private static let originKey = "overlayTopLeft"

    init(model: OverlayModel) {
        self.model = model
        super.init()

        // The SwiftUI content draws its own opaque rounded surface and border, so
        // the window stays clear and its shadow follows that shape.
        let root = OverlayRootView(model: model) { [weak self] size in
            self?.fit(to: size)
        }
        let hosting = NSHostingView(rootView: root)
        hosting.sizingOptions = []
        hosting.translatesAutoresizingMaskIntoConstraints = true
        hosting.autoresizingMask = [.width, .height]

        panel.contentView = hosting
        panel.delegate = self
        panel.onCancel = { [weak self] in self?.hide() }
        panel.commandKeyHandler = { [weak self] key in
            guard let self else { return false }
            switch key {
            case "z": return self.model.handle(.undo)
            case "b": return self.model.handle(.toggleTotals)
            default: return false
            }
        }
        model.hidePanel = { [weak self] in self?.hide() }
    }

    var isVisible: Bool { panel.isVisible && !isHiding }

    /// Double-⌘: hide when the overlay has focus; otherwise bring it up (or back
    /// into focus after the user clicked into Fusion).
    func toggle() {
        if isVisible && panel.isKeyWindow { hide() } else { show() }
    }

    func show() {
        let wasVisible = panel.isVisible && !isHiding
        isHiding = false
        if !panel.isVisible { position() }
        panel.orderFrontRegardless()
        panel.makeKey() // key without activating: Fusion stays the active app
        if !wasVisible { fade(to: 1, from: panel.isVisible ? panel.alphaValue : 0) }
        model.didShow()
    }

    func hide() {
        guard panel.isVisible, !isHiding else { return }
        saveOrigin()
        model.didHide()
        isHiding = true
        fade(to: 0) { [weak self] in
            guard let self, self.isHiding else { return } // shown again mid-fade
            self.isHiding = false
            self.panel.orderOut(nil)
            self.panel.alphaValue = 1
        }
    }

    /// True while the hide fade runs; show() cancels it.
    private var isHiding = false

    /// Short fades in and out, as quiet as Wispr's bar. Instant with Reduce Motion.
    private func fade(to alpha: CGFloat, from start: CGFloat? = nil, completion: (@MainActor () -> Void)? = nil) {
        if let start { panel.alphaValue = start }
        guard !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion else {
            panel.alphaValue = alpha
            completion?()
            return
        }
        NSAnimationContext.runAnimationGroup({ context in
            context.duration = alpha > 0 ? 0.14 : 0.1
            context.timingFunction = CAMediaTimingFunction(name: alpha > 0 ? .easeOut : .easeIn)
            panel.animator().alphaValue = alpha
        }, completionHandler: {
            MainActor.assumeIsolated { completion?() }
        })
    }

    // MARK: Sizing and position

    /// Resizes to the content, keeping the top edge fixed so the panel grows
    /// downward when sections expand. Growing applies at once, so the content
    /// can animate into the space. Shrinking waits for the content's animation to
    /// finish, so it isn't clipped mid-animation.
    private func fit(to size: CGSize) {
        let height = ceil(max(size.height, 40))
        shrinkTask?.cancel()
        shrinkTask = nil
        if height < panel.frame.height - 0.5, panel.isVisible,
           !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion {
            shrinkTask = Task { [weak self] in
                try? await Task.sleep(for: Theme.shrinkDelay)
                guard !Task.isCancelled else { return }
                self?.resize(height: height)
            }
        } else {
            resize(height: height)
        }
    }

    private var shrinkTask: Task<Void, Never>?

    private func resize(height: CGFloat) {
        var frame = panel.frame
        guard abs(frame.height - height) > 0.5 || abs(frame.width - OverlayLayout.width) > 0.5 else { return }
        let top = frame.maxY
        frame.size = CGSize(width: OverlayLayout.width, height: height)
        frame.origin.y = top - height
        panel.setFrame(frame, display: true)
        panel.invalidateShadow()
    }

    private func position() {
        let size = panel.frame.size
        if let saved = UserDefaults.standard.string(forKey: Self.originKey).flatMap(Self.parsePoint),
           NSScreen.screens.contains(where: { $0.visibleFrame.insetBy(dx: -20, dy: -20).contains(saved) }) {
            panel.setFrameTopLeftPoint(saved)
            return
        }
        let mouse = NSEvent.mouseLocation
        let screen = NSScreen.screens.first(where: { $0.frame.contains(mouse) }) ?? NSScreen.main
        guard let visible = screen?.visibleFrame else { return }
        let topLeft = NSPoint(x: visible.midX - size.width / 2, y: visible.maxY - 80)
        panel.setFrameTopLeftPoint(topLeft)
    }

    private func saveOrigin() {
        let frame = panel.frame
        UserDefaults.standard.set("\(frame.minX),\(frame.maxY)", forKey: Self.originKey)
    }

    func windowDidMove(_ notification: Notification) {
        if panel.isVisible { saveOrigin() }
    }

    private static func parsePoint(_ text: String) -> NSPoint? {
        let parts = text.split(separator: ",").compactMap { Double($0) }
        return parts.count == 2 ? NSPoint(x: parts[0], y: parts[1]) : nil
    }
}
