import AppKit
import Observation
import OverlayCore

/// State and actions behind the overlay. Talks to the daemon; the views only read
/// this and call its methods.
@MainActor
@Observable
final class OverlayModel {
    enum Connection: Equatable {
        case unknown
        case connected
        /// Daemon not reachable or no daemon.key yet.
        case daemonDown(String)
        /// Daemon reachable but a request failed; the last context stays visible.
        case error(String)
    }

    struct Toast: Equatable, Identifiable {
        let id = UUID()
        var message: String
        var ok: Bool
        var pending: Bool
        var canUndo: Bool
    }

    private(set) var context: OverlayContext?
    private(set) var connection: Connection = .unknown
    private(set) var field = CommandFieldState()
    private(set) var askingClaude = false
    private(set) var committing = false
    private(set) var toast: Toast?
    private(set) var login: LoginStart?
    private(set) var loginError: String?
    var showIssues = false
    var showTotals: Bool = UserDefaults.standard.bool(forKey: "showTotals") {
        didSet { UserDefaults.standard.set(showTotals, forKey: "showTotals") }
    }
    /// Bumped each time the panel opens; the command field focuses itself on change.
    private(set) var focusRequest = 0

    @ObservationIgnored let client: DaemonClient
    @ObservationIgnored var hidePanel: () -> Void = {}
    @ObservationIgnored private let previewDebouncer: Debouncer<String, OverlayCore.Preview>
    @ObservationIgnored private var refreshTask: Task<Void, Never>?
    @ObservationIgnored private var claudeTask: Task<Void, Never>?
    @ObservationIgnored private var toastTask: Task<Void, Never>?
    /// Orders context updates: a response only applies if no newer request's
    /// context has been applied (a slow poll must not undo a commit's context).
    @ObservationIgnored private var contextStamp = 0
    @ObservationIgnored private var appliedStamp = 0

    init(client: DaemonClient = DaemonClient()) {
        self.client = client
        previewDebouncer = Debouncer(delay: .milliseconds(100)) { [client] text in
            try await client.preview(text: text)
        }
        previewDebouncer.onResult = { [weak self] text, result in
            self?.handlePreview(text: text, result: result)
        }
    }

    var chip: PreviewChip? {
        PreviewChip.make(state: field, askingClaude: askingClaude, committing: committing)
    }

    var isBusy: Bool { committing || askingClaude }

    // MARK: Visibility

    func didShow() {
        focusRequest &+= 1
        refreshTask?.cancel()
        refreshTask = Task { [weak self] in
            await self?.loadContext(cached: true)
            while !Task.isCancelled {
                await self?.loadContext(cached: false)
                try? await Task.sleep(for: .seconds(2))
            }
        }
        if !field.trimmedText.isEmpty { previewDebouncer.submit(field.trimmedText) }
    }

    func didHide() {
        refreshTask?.cancel()
        refreshTask = nil
        previewDebouncer.cancel()
    }

    func retry() {
        connection = .unknown
        didShow()
    }

    // MARK: Context

    private func nextStamp() -> Int {
        contextStamp += 1
        return contextStamp
    }

    private func loadContext(cached: Bool) async {
        let stamp = nextStamp()
        do {
            let ctx = try await client.context(cached: cached)
            apply(context: ctx, stamp: stamp)
        } catch is CancellationError {
            return
        } catch let error as DaemonError {
            if Task.isCancelled { return }
            if error.meansDaemonDown {
                connection = .daemonDown(error.userMessage)
            } else if !cached {
                connection = .error(error.userMessage)
            }
        } catch {
            if !Task.isCancelled { connection = .error(error.localizedDescription) }
        }
    }

    private func apply(context ctx: OverlayContext, stamp: Int) {
        guard stamp >= appliedStamp else { return }
        appliedStamp = stamp
        let previousBody = context?.selection.body
        context = ctx
        connection = .connected
        if ctx.service.backend == .ok { login = nil; loginError = nil }

        // Preview results depend on the selected body's holes: re-preview when
        // the selection changes under a typed command.
        let body = ctx.selection.body
        if body?.token != previousBody?.token || body?.holes != previousBody?.holes,
           !field.trimmedText.isEmpty, field.currentPending == nil {
            previewDebouncer.submit(field.trimmedText)
        }
    }

    // MARK: Command field

    func textChanged(_ text: String) {
        field.text = text
        let trimmed = field.trimmedText
        if let pending = field.pending, pending.forText != trimmed { field.pending = nil }
        if askingClaude {
            claudeTask?.cancel()
            askingClaude = false
        }
        if trimmed.isEmpty {
            previewDebouncer.cancel()
            field.preview = nil
            field.previewText = nil
        } else {
            previewDebouncer.submit(trimmed)
        }
    }

    private func handlePreview(text: String, result: Result<OverlayCore.Preview, any Error>) {
        switch result {
        case .success(let preview):
            field.preview = preview
            field.previewText = text
        case .failure(let error):
            if let error = error as? DaemonError, error.meansDaemonDown {
                connection = .daemonDown(error.userMessage)
            }
            let message = (error as? DaemonError)?.userMessage ?? error.localizedDescription
            field.preview = OverlayCore.Preview(ok: false, error: message)
            field.previewText = text
        }
    }

    /// Returns true when the key was consumed.
    @discardableResult
    func handle(_ key: FieldKey) -> Bool {
        var state = field
        state.isBusy = isBusy
        return perform(KeyCommandRouter.route(key, state: state), retryEnter: true)
    }

    private func perform(_ action: CommandAction, retryEnter: Bool) -> Bool {
        switch action {
        case .none:
            return true
        case .commit(let text, let intent):
            commit(text: text, intent: intent, clearsField: true)
        case .askClaude(let text):
            askClaude(text: text)
        case .previewNow(let text):
            guard retryEnter else { return true }
            Task { [weak self] in
                guard let self else { return }
                _ = await self.previewDebouncer.flush(text)
                guard self.field.trimmedText == text else { return }
                var state = self.field
                state.isBusy = self.isBusy
                let next = KeyCommandRouter.route(.enter, state: state)
                _ = self.perform(next, retryEnter: false)
            }
        case .acceptSuggestion(let pending):
            field.pending = pending
        case .hide:
            hidePanel()
        case .daemonUndo:
            undo()
        case .textUndo:
            return false
        case .toggleTotals:
            showTotals.toggle()
        }
        return true
    }

    // MARK: Actions

    func commit(text: String, intent: JSONValue, clearsField: Bool, anchor: String? = nil) {
        guard !committing else { return }
        committing = true
        let stamp = nextStamp()
        Task { [weak self, client] in
            do {
                let result = try await client.commit(text: text, intent: intent, anchor: anchor)
                guard let self else { return }
                self.apply(result: result, stamp: stamp, canUndo: result.ok)
                if result.ok && clearsField && self.field.trimmedText == text { self.clearField() }
            } catch {
                self?.showError(error)
            }
            self?.committing = false
        }
    }

    func applyDriftFix(_ fix: DriftFix) {
        // A drift fix is a quantity worked out for this body; refuse it if the selection has moved on.
        commit(text: fix.label, intent: fix.intent, clearsField: false, anchor: context?.selection.body?.anchor)
    }

    func undo() {
        guard !committing else { return }
        committing = true
        let stamp = nextStamp()
        Task { [weak self, client] in
            do {
                let result = try await client.undo()
                self?.apply(result: result, stamp: stamp, canUndo: false)
            } catch {
                self?.showError(error)
            }
            self?.committing = false
        }
    }

    func resolve(issue: Issue, action: IssueAction) {
        guard !committing else { return }
        committing = true
        let stamp = nextStamp()
        Task { [weak self, client] in
            do {
                let result = try await client.resolveIssue(id: issue.id, action: action.action, token: action.token)
                self?.apply(result: result, stamp: stamp, canUndo: false)
            } catch {
                self?.showError(error)
            }
            self?.committing = false
        }
    }

    private func askClaude(text: String) {
        claudeTask?.cancel()
        askingClaude = true
        claudeTask = Task { [weak self, client] in
            do {
                let preview = try await client.askClaude(text: text)
                guard let self, !Task.isCancelled, self.field.trimmedText == text else { return }
                if preview.ok, let intent = preview.intent {
                    self.field.pending = PendingIntent(origin: .claude, intent: intent,
                                                       summary: preview.summary, forText: text)
                } else {
                    var failed = preview
                    failed.canAskClaude = false // don't loop on Enter
                    if failed.error == nil { failed.error = "Claude couldn't turn that into a command" }
                    self.field.preview = failed
                    self.field.previewText = text
                }
            } catch is CancellationError {
            } catch {
                guard let self, !Task.isCancelled else { return }
                let message = (error as? DaemonError)?.userMessage ?? error.localizedDescription
                self.field.preview = OverlayCore.Preview(ok: false, error: "Claude: \(message)")
                self.field.previewText = text
            }
            if !Task.isCancelled { self?.askingClaude = false }
        }
    }

    func connect() {
        loginError = nil
        Task { [weak self, client] in
            do {
                let start = try await client.login()
                self?.login = start
                if let url = URL(string: start.verificationUriComplete) {
                    NSWorkspace.shared.open(url)
                }
            } catch {
                self?.loginError = (error as? DaemonError)?.userMessage ?? error.localizedDescription
            }
        }
    }

    func dismissToast() {
        toast = nil
    }

    // MARK: Helpers

    private func clearField() {
        previewDebouncer.cancel()
        field = CommandFieldState()
    }

    private func apply(result: ActionResult, stamp: Int, canUndo: Bool) {
        if let ctx = result.context { apply(context: ctx, stamp: stamp) }
        var message = result.message.isEmpty ? (result.ok ? "Done" : "Failed") : result.message
        if result.pending { message += " (queued — will sync when online)" }
        show(Toast(message: message, ok: result.ok, pending: result.pending, canUndo: canUndo))
    }

    private func showError(_ error: any Error) {
        if let error = error as? DaemonError, error.meansDaemonDown {
            connection = .daemonDown(error.userMessage)
        }
        let message = (error as? DaemonError)?.userMessage ?? error.localizedDescription
        show(Toast(message: message, ok: false, pending: false, canUndo: false))
    }

    private func show(_ toast: Toast) {
        self.toast = toast
        toastTask?.cancel()
        let id = toast.id
        toastTask = Task { [weak self] in
            try? await Task.sleep(for: .seconds(12))
            guard !Task.isCancelled, let self, self.toast?.id == id else { return }
            self.toast = nil
        }
    }
}
