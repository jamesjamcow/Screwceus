import AppKit
import OverlayCore

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private let model = OverlayModel(client: AppDelegate.makeClient())
    private lazy var panelController = OverlayPanelController(model: model)
    private let hotkey = HotkeyMonitor()

    private var statusItem: NSStatusItem?
    private let daemonItem = NSMenuItem(title: "Daemon: checking…", action: nil, keyEquivalent: "")
    private let codeItem = NSMenuItem(title: "", action: nil, keyEquivalent: "")
    private let accessibilityItem = NSMenuItem(title: "Grant Accessibility for double-⌘…",
                                               action: #selector(openAccessibility), keyEquivalent: "")
    private var trustTimer: Timer?

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
        setUpStatusItem()

        hotkey.onDoubleTap = { [weak self] in self?.panelController.toggle() }
        hotkey.start()

        // SCREWCEUS_OVERLAY_NO_AX_PROMPT=1 skips the system dialog (smoke tests).
        let prompt = ProcessInfo.processInfo.environment["SCREWCEUS_OVERLAY_NO_AX_PROMPT"] != "1"
        let trusted = Accessibility.isTrusted(prompt: prompt)
        accessibilityItem.isHidden = trusted
        if !trusted { watchForTrust() }

        let env = ProcessInfo.processInfo.environment
        if let path = env["SCREWCEUS_OVERLAY_SNAPSHOT"] {
            if let name = env["SCREWCEUS_OVERLAY_APPEARANCE"] {
                NSApp.appearance = NSAppearance(named: name == "light" ? .aqua : .darkAqua)
            }
            panelController.show()
            snapshot(to: URL(fileURLWithPath: path))
        } else if env["SCREWCEUS_OVERLAY_SHOW_ON_LAUNCH"] == "1" {
            panelController.show()
        }
    }

    /// Dev overrides: SCREWCEUS_DAEMON_URL and SCREWCEUS_DAEMON_KEY_FILE point the
    /// overlay at a different daemon (e.g. a fake one in tests).
    private static func makeClient() -> DaemonClient {
        let env = ProcessInfo.processInfo.environment
        let baseURL = env["SCREWCEUS_DAEMON_URL"].flatMap(URL.init(string:)) ?? DaemonClient.defaultBaseURL
        let keyURL = env["SCREWCEUS_DAEMON_KEY_FILE"].map { URL(fileURLWithPath: $0) } ?? FileDaemonKeyProvider.defaultURL
        return DaemonClient(baseURL: baseURL, keyProvider: FileDaemonKeyProvider(url: keyURL))
    }

    /// Dev aid: SCREWCEUS_OVERLAY_SNAPSHOT=/path.png renders the panel to a PNG
    /// after 3 s and quits. Uses cacheDisplay, so no Screen Recording permission.
    /// SCREWCEUS_OVERLAY_SNAPSHOT_TEXT types into the command field first, and
    /// SCREWCEUS_OVERLAY_SNAPSHOT_KEYS (e.g. "tab,enter") sends keys after it.
    private func snapshot(to url: URL) {
        let env = ProcessInfo.processInfo.environment
        Task { [weak self] in
            try? await Task.sleep(for: .seconds(1))
            if let text = env["SCREWCEUS_OVERLAY_SNAPSHOT_TEXT"] {
                self?.model.textChanged(text)
                try? await Task.sleep(for: .milliseconds(600))
            }
            for key in (env["SCREWCEUS_OVERLAY_SNAPSHOT_KEYS"] ?? "").split(separator: ",") {
                let fieldKey: FieldKey? = switch key {
                case "enter": .enter
                case "tab": .tab
                case "undo": .undo
                case "totals": .toggleTotals
                default: nil
                }
                if let fieldKey { self?.model.handle(fieldKey) }
                try? await Task.sleep(for: .milliseconds(600))
            }
            if env["SCREWCEUS_OVERLAY_SNAPSHOT_ISSUES"] == "1" { self?.model.showIssues = true }
            try? await Task.sleep(for: .seconds(1))
            guard let view = self?.panelController.panel.contentView,
                  let rep = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { return }
            view.cacheDisplay(in: view.bounds, to: rep)
            try? rep.representation(using: .png, properties: [:])?.write(to: url)
            NSApp.terminate(nil)
        }
    }

    // MARK: Status item

    private func setUpStatusItem() {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let button = item.button {
            if let image = NSImage(systemSymbolName: "screwdriver", accessibilityDescription: "Screwceus") {
                image.isTemplate = true
                button.image = image
            } else {
                button.title = "Sc"
            }
            button.toolTip = "Screwceus — double-tap ⌘ to toggle the overlay"
        }

        let menu = NSMenu()
        menu.delegate = self
        menu.autoenablesItems = false

        let show = NSMenuItem(title: "Show Overlay", action: #selector(showOverlay), keyEquivalent: "")
        show.target = self
        menu.addItem(show)
        let hint = NSMenuItem(title: "Double-tap ⌘ anywhere to toggle", action: nil, keyEquivalent: "")
        hint.isEnabled = false
        menu.addItem(hint)
        menu.addItem(.separator())

        let connect = NSMenuItem(title: "Connect Account…", action: #selector(connectAccount), keyEquivalent: "")
        connect.target = self
        menu.addItem(connect)
        codeItem.isEnabled = false
        codeItem.isHidden = true
        menu.addItem(codeItem)

        daemonItem.isEnabled = false
        menu.addItem(daemonItem)

        accessibilityItem.target = self
        menu.addItem(accessibilityItem)

        menu.addItem(.separator())
        let quit = NSMenuItem(title: "Quit Screwceus", action: #selector(quit), keyEquivalent: "q")
        quit.target = self
        menu.addItem(quit)

        item.menu = menu
        statusItem = item
    }

    func menuWillOpen(_ menu: NSMenu) {
        accessibilityItem.isHidden = Accessibility.isTrusted(prompt: false)
        if let login = model.login {
            codeItem.title = "Code: \(login.userCode) — confirm in browser"
            codeItem.isHidden = false
        } else {
            codeItem.isHidden = true
        }
        daemonItem.title = "Daemon: checking…"
        let client = model.client
        Task { [weak self] in
            let ok = await client.health()
            self?.daemonItem.title = ok
                ? "Daemon: running on 127.0.0.1:47820"
                : "Daemon: not running — run `screwceus-local serve`"
        }
    }

    // MARK: Actions

    @objc private func showOverlay() {
        panelController.show()
    }

    @objc private func connectAccount() {
        panelController.show()
        model.connect()
    }

    @objc private func openAccessibility() {
        _ = Accessibility.isTrusted(prompt: true)
        Accessibility.openSettings()
    }

    @objc private func quit() {
        NSApp.terminate(nil)
    }

    // MARK: Accessibility

    /// Polls (no AI, a local syscall) until Accessibility is granted, then
    /// reinstalls the global monitor so double-⌘ works without a relaunch.
    private func watchForTrust() {
        trustTimer?.invalidate()
        trustTimer = Timer.scheduledTimer(withTimeInterval: 3, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated {
                guard Accessibility.isTrusted(prompt: false) else { return }
                self?.trustTimer?.invalidate()
                self?.trustTimer = nil
                self?.accessibilityItem.isHidden = true
                self?.hotkey.start()
            }
        }
    }
}

@main
enum ScrewceusOverlayMain {
    @MainActor
    static func main() {
        let app = NSApplication.shared
        let delegate = AppDelegate()
        app.delegate = delegate
        app.setActivationPolicy(.accessory)
        withExtendedLifetime(delegate) {
            app.run()
        }
    }
}
