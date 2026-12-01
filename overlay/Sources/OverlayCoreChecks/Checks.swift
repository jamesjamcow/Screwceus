import Foundation
import os
import OverlayCore

// `swift run OverlayCoreChecks`: a tiny test runner. The Command Line Tools have
// neither XCTest nor the Swift Testing macro plugin, so `swift test` can't build.

@MainActor
final class Runner {
    private var failures: [String] = []
    private var passed = 0
    private var current = ""

    func check(_ condition: @autoclosure () -> Bool, _ message: String = "",
               file: StaticString = #fileID, line: UInt = #line) {
        if condition() {
            passed += 1
        } else {
            failures.append("\(current): \(message.isEmpty ? "check failed" : message) (\(file):\(line))")
        }
    }

    func equal<T: Equatable>(_ actual: T, _ expected: T, _ message: String = "",
                             file: StaticString = #fileID, line: UInt = #line) {
        check(actual == expected, "\(message) expected \(expected), got \(actual)", file: file, line: line)
    }

    func run(_ name: String, _ body: () throws -> Void) {
        current = name
        do { try body() } catch { failures.append("\(name): threw \(error)") }
    }

    func runAsync(_ name: String, _ body: () async throws -> Void) async {
        current = name
        do { try await body() } catch { failures.append("\(name): threw \(error)") }
    }

    func finish() -> Int32 {
        if failures.isEmpty {
            print("OverlayCoreChecks: all \(passed) checks passed")
            return 0
        }
        print("OverlayCoreChecks: \(failures.count) failed, \(passed) passed")
        for failure in failures { print("  FAIL \(failure)") }
        return 1
    }
}

func decode<T: Decodable>(_ type: T.Type, _ json: String) throws -> T {
    try JSONDecoder().decode(type, from: Data(json.utf8))
}

/// Semantic JSON equality via Foundation (key order and 12 vs 12.0 don't matter).
func sameJSON(_ a: Data, _ b: Data) -> Bool {
    guard let x = try? JSONSerialization.jsonObject(with: a), let y = try? JSONSerialization.jsonObject(with: b) else {
        return false
    }
    return (x as AnyObject).isEqual(y)
}

// MARK: - Fakes

final class RecordingTransport: HTTPTransport {
    struct Reply: Sendable { var status: Int; var body: String }
    private let state: OSAllocatedUnfairLock<(replies: [Reply], requests: [URLRequest])>

    init(_ replies: [Reply]) {
        state = OSAllocatedUnfairLock(initialState: (replies, []))
    }

    var requests: [URLRequest] { state.withLock { $0.requests } }

    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let reply: Reply = state.withLock { s in
            s.requests.append(request)
            return s.replies.isEmpty ? Reply(status: 500, body: "{}") : s.replies.removeFirst()
        }
        let response = HTTPURLResponse(url: request.url!, statusCode: reply.status, httpVersion: "HTTP/1.1",
                                       headerFields: ["Content-Type": "application/json"])!
        return (Data(reply.body.utf8), response)
    }
}

struct FailingTransport: HTTPTransport {
    var code: URLError.Code
    func send(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) { throw URLError(code) }
}

final class RotatingKeyProvider: DaemonKeyProvider {
    private let reloads = OSAllocatedUnfairLock(initialState: 0)
    func key(reload: Bool) -> String? {
        if reload { reloads.withLock { $0 += 1 } }
        return reloads.withLock { $0 } == 0 ? "old-key" : "new-key"
    }
}

// MARK: - Checks

@main
struct OverlayCoreChecks {
    @MainActor
    static func main() async {
        let t = Runner()
        decodingChecks(t)
        intentChecks(t)
        doubleTapChecks(t)
        routerChecks(t)
        chipAndFormatChecks(t)
        await clientChecks(t)
        await debouncerChecks(t)
        exit(t.finish())
    }

    @MainActor
    static func decodingChecks(_ t: Runner) {
        t.run("decode full OverlayContext") {
            let ctx = try decode(OverlayContext.self, Fixtures.fullContext)
            t.equal(ctx.service, ServiceStatus(backend: .ok, fusion: .ok, pendingWrites: 2))
            t.equal(ctx.document?.name, "Drone Frame v14")
            t.equal(ctx.document?.documentId, "urn:adsk.wipprod:dm.lineage:abc123")
            t.equal(ctx.project, ProjectRef(id: 7, name: "Drone Frame v14"))
            t.equal(ctx.selection.kind, .body)
            let body = try require(ctx.selection.body, t)
            t.equal(body.componentName, "Left motor bracket")
            t.equal(body.status, .live)
            t.equal(body.instanceCount, 2)
            t.equal(body.holes, [HoleGroup(diameterMm: 3.4, count: 2), HoleGroup(diameterMm: 5.5, count: 1)])
            t.equal(body.lines.count, 2)
            t.equal(body.lines[0].total, 6)
            t.equal(body.lines[0].drift, "holes 3×Ø3.4 → 2×Ø3.4")
            t.equal(body.lines[0].driftFix?.label, "set to 2")
            t.equal(body.lines[0].driftFix?.intent["op"], .string("set"))
            t.check(body.lines[1].driftFix == nil)
            t.equal(ctx.issues.count, 2)
            t.equal(ctx.issues[0].kind, .missing)
            t.equal(ctx.issues[0].actions.map(\.action), ["relink", "retire"])
            t.equal(ctx.issues[0].actions[0].token, "tok-9")
            t.check(ctx.issues[0].actions[1].token == nil)
            t.equal(ctx.issues[1].kind, .similar)
            t.check(ctx.issues[1].anchor == nil)
            t.equal(ctx.bom.map(\.total), [6, 4])
        }
        t.run("decode empty and untracked contexts") {
            let empty = try decode(OverlayContext.self, Fixtures.emptyContext)
            t.equal(empty.service.backend, .unauthenticated)
            t.equal(empty.service.fusion, .unavailable)
            t.check(empty.document == nil && empty.project == nil && empty.selection.body == nil)
            t.equal(empty.selection.kind, SelectionKind.none)

            let untracked = try decode(OverlayContext.self, Fixtures.untrackedContext)
            t.equal(untracked.service.backend, .offline)
            t.equal(untracked.service.fusion, .busy)
            t.check(untracked.document?.documentId == nil, "unsaved doc has null id")
            t.equal(untracked.selection.body?.status, .untracked)
            t.check(untracked.selection.body?.anchor == nil)
        }
        t.run("lenient decoding") {
            let json = """
            {"service": {"backend": "sideways", "fusion": "ok"}, "selection": {"kind": "teapot", "body": null}}
            """
            let ctx = try decode(OverlayContext.self, json)
            t.equal(ctx.service.backend, .unknown)
            t.equal(ctx.service.pendingWrites, 0)
            t.equal(ctx.selection.kind, .unknown)
            t.check(ctx.issues.isEmpty && ctx.bom.isEmpty)
        }
        t.run("decode Preview shapes") {
            let ok = try decode(Preview.self, Fixtures.okPreview)
            t.check(ok.ok)
            t.equal(ok.source, .grammar)
            t.equal(ok.summary, "+3 M3×12 screw")
            t.equal(ok.warnings, [PreviewWarning(code: "more_than_holes", message: "3 screws but only 2 Ø3.4 holes")])
            t.equal(ok.suggestion?.summary, "+3 M3×10 screw")
            t.check(!ok.canAskClaude)

            let bad = try decode(Preview.self, Fixtures.errorPreview)
            t.check(!bad.ok)
            t.check(bad.intent == nil, "null intent decodes as nil")
            t.check(bad.source == nil)
            t.equal(bad.error, "didn't understand 'fancy'")
            t.check(bad.canAskClaude)

            let claude = try decode(Preview.self, Fixtures.claudePreview)
            t.equal(claude.source, .claude)
            t.equal(claude.intent?["op"], .string("remove"))
        }
        t.run("decode ActionResult and login") {
            let result = try decode(ActionResult.self, Fixtures.actionResult)
            t.check(result.ok && !result.pending)
            t.equal(result.message, "Left motor bracket: +3 M3×12 screw")
            t.equal(result.context?.selection.body?.name, "Body1")

            let failed = try decode(ActionResult.self, Fixtures.pendingActionResultNoContext)
            t.check(!failed.ok && failed.context == nil)

            let login = try decode(LoginStart.self, Fixtures.login)
            t.equal(login.userCode, "ABCD-EFGH")
            t.equal(login.verificationUriComplete, "http://localhost:8000/connect?code=ABCD-EFGH")
        }
        t.run("decode Issue alone") {
            let issue = try decode(Issue.self, """
            {"id": "duplicate:a", "kind": "duplicate", "message": "Two bodies share an anchor", "anchor": "a",
             "actions": [{"action": "fresh", "label": "Start fresh", "token": "t2"}]}
            """)
            t.equal(issue.kind, .duplicate)
            t.equal(issue.actions.first?.action, "fresh")
        }
    }

    @MainActor
    static func intentChecks(_ t: Runner) {
        t.run("intent round-trips through CommitRequest") {
            for fixture in [Fixtures.addIntent, Fixtures.undoIntent, Fixtures.clearIntent] {
                let intent = try decode(JSONValue.self, fixture)
                let body = try JSONEncoder().encode(CommitRequest(text: "add 3 m3x12", intent: intent))
                let back = try JSONDecoder().decode([String: JSONValue].self, from: body)
                t.equal(back["text"], .string("add 3 m3x12"))
                t.equal(back["intent"], intent)
                let reencoded = try JSONEncoder().encode(back["intent"]!)
                t.check(sameJSON(reencoded, Data(fixture.utf8)), "semantic JSON equality for \(fixture)")
            }
        }
        t.run("intent keeps snake_case keys, ints and nulls") {
            let intent = try decode(JSONValue.self, Fixtures.addIntent)
            let text = String(decoding: try JSONEncoder().encode(intent), as: UTF8.self)
            t.check(text.contains("\"length_mm\""), "length_mm survives: \(text)")
            t.check(text.contains("\"quantity\":3"), "quantity stays an int: \(text)")
            let withNull = try decode(JSONValue.self, #"{"head": null, "x": [1, 2.5, true, "s"]}"#)
            t.equal(withNull["head"], .null)
            t.equal(withNull["x"], .array([.int(1), .double(2.5), .bool(true), .string("s")]))
        }
        t.run("issue request sends explicit null token") {
            let data = try JSONEncoder().encode(IssueRequest(issueId: "similar:x", action: "dismiss", token: nil))
            let obj = try decode(JSONValue.self, String(decoding: data, as: UTF8.self))
            t.equal(obj, .object(["issue_id": .string("similar:x"), "action": .string("dismiss"), "token": .null]))
        }
    }

    @MainActor
    static func doubleTapChecks(_ t: Runner) {
        func run(_ events: [HotkeyEvent]) -> [Bool] {
            var detector = DoubleTapDetector()
            return events.map { detector.handle($0) }
        }
        let cmd = ModifierSet.command
        let none = ModifierSet()

        t.run("valid double tap fires on second release") {
            let fired = run([.flagsChanged(cmd, at: 0.00), .flagsChanged(none, at: 0.08),
                             .flagsChanged(cmd, at: 0.20), .flagsChanged(none, at: 0.28)])
            t.equal(fired, [false, false, false, true])
        }
        t.run("third tap does not fire again; fourth pair does") {
            let fired = run([.flagsChanged(cmd, at: 0.0), .flagsChanged(none, at: 0.1),
                             .flagsChanged(cmd, at: 0.2), .flagsChanged(none, at: 0.3),
                             .flagsChanged(cmd, at: 0.4), .flagsChanged(none, at: 0.5),
                             .flagsChanged(cmd, at: 0.6), .flagsChanged(none, at: 0.7)])
            t.equal(fired, [false, false, false, true, false, false, false, true])
        }
        t.run("too slow between taps") {
            let fired = run([.flagsChanged(cmd, at: 0.0), .flagsChanged(none, at: 0.1),
                             .flagsChanged(cmd, at: 0.5), .flagsChanged(none, at: 0.6)])
            t.equal(fired.last, false)
            // ...but the late press starts a new sequence.
            var detector = DoubleTapDetector()
            for e in [HotkeyEvent.flagsChanged(cmd, at: 0.0), .flagsChanged(none, at: 0.1),
                      .flagsChanged(cmd, at: 0.5), .flagsChanged(none, at: 0.6), .flagsChanged(cmd, at: 0.7)] {
                _ = detector.handle(e)
            }
            t.check(detector.handle(.flagsChanged(none, at: 0.8)), "late press restarts the sequence")
        }
        t.run("other key in between") {
            let between = run([.flagsChanged(cmd, at: 0.0), .flagsChanged(none, at: 0.1), .keyDown(at: 0.15),
                               .flagsChanged(cmd, at: 0.2), .flagsChanged(none, at: 0.3)])
            t.equal(between.last, false)
            let chord = run([.flagsChanged(cmd, at: 0.0), .keyDown(at: 0.05), .flagsChanged(none, at: 0.1),
                             .flagsChanged(cmd, at: 0.2), .flagsChanged(none, at: 0.3)])
            t.equal(chord.last, false, "⌘C then ⌘ must not fire")
            let secondChord = run([.flagsChanged(cmd, at: 0.0), .flagsChanged(none, at: 0.1),
                                   .flagsChanged(cmd, at: 0.2), .keyDown(at: 0.22), .flagsChanged(none, at: 0.3)])
            t.equal(secondChord.last, false, "⌘ then ⌘V must not fire")
        }
        t.run("⌘ held too long") {
            let firstLong = run([.flagsChanged(cmd, at: 0.0), .flagsChanged(none, at: 0.6),
                                 .flagsChanged(cmd, at: 0.7), .flagsChanged(none, at: 0.8)])
            t.equal(firstLong.last, false)
            let secondLong = run([.flagsChanged(cmd, at: 0.0), .flagsChanged(none, at: 0.1),
                                  .flagsChanged(cmd, at: 0.2), .flagsChanged(none, at: 0.9)])
            t.equal(secondLong.last, false)
        }
        t.run("⌘ plus another modifier") {
            let withShift = run([.flagsChanged(cmd, at: 0.0), .flagsChanged([.command, .shift], at: 0.03),
                                 .flagsChanged(cmd, at: 0.05), .flagsChanged(none, at: 0.08),
                                 .flagsChanged(cmd, at: 0.2), .flagsChanged(none, at: 0.3)])
            t.equal(withShift, [false, false, false, false, false, false],
                    "poisoned first tap; second tap only starts a new sequence")
            let shiftBetween = run([.flagsChanged(cmd, at: 0.0), .flagsChanged(none, at: 0.1),
                                    .flagsChanged(.shift, at: 0.12), .flagsChanged(none, at: 0.14),
                                    .flagsChanged(cmd, at: 0.2), .flagsChanged(none, at: 0.3)])
            t.equal(shiftBetween.last, false)
            let optionOnly = run([.flagsChanged(.option, at: 0.0), .flagsChanged(none, at: 0.1),
                                  .flagsChanged(.option, at: 0.2), .flagsChanged(none, at: 0.3)])
            t.equal(optionOnly.last, false)
        }
    }

    @MainActor
    static func routerChecks(_ t: Runner) {
        t.run("enter routing") {
            let ok = try decode(Preview.self, Fixtures.okPreview)
            let bad = try decode(Preview.self, Fixtures.errorPreview)
            let intent = try decode(JSONValue.self, Fixtures.addIntent)

            var s = CommandFieldState(text: "add 3 m3x12 ", preview: ok, previewText: "add 3 m3x12")
            t.equal(KeyCommandRouter.route(.enter, state: s), .commit(text: "add 3 m3x12", intent: intent))

            s.isBusy = true
            t.equal(KeyCommandRouter.route(.enter, state: s), CommandAction.none, "busy ignores Enter")

            s = CommandFieldState(text: "add 3 m3x12 more", preview: ok, previewText: "add 3 m3x12")
            t.equal(KeyCommandRouter.route(.enter, state: s), .previewNow(text: "add 3 m3x12 more"), "stale preview")

            s = CommandFieldState(text: "fancy", preview: bad, previewText: "fancy")
            t.equal(KeyCommandRouter.route(.enter, state: s), .askClaude(text: "fancy"))

            var noClaude = bad
            noClaude.canAskClaude = false
            s = CommandFieldState(text: "fancy", preview: noClaude, previewText: "fancy")
            t.equal(KeyCommandRouter.route(.enter, state: s), CommandAction.none)

            s = CommandFieldState(text: "   ")
            t.equal(KeyCommandRouter.route(.enter, state: s), CommandAction.none, "empty field")

            let claudeIntent = JSONValue.object(["op": .string("clear")])
            s = CommandFieldState(text: "fancy", preview: bad, previewText: "fancy",
                                  pending: PendingIntent(origin: .claude, intent: claudeIntent, summary: "clear",
                                                         forText: "fancy"))
            t.equal(KeyCommandRouter.route(.enter, state: s), .commit(text: "fancy", intent: claudeIntent),
                    "second Enter commits Claude's answer")
            s.text = "fancy2"
            t.equal(KeyCommandRouter.route(.enter, state: s), .previewNow(text: "fancy2"), "edit discards pending")
        }
        t.run("tab, escape, undo, totals") {
            let ok = try decode(Preview.self, Fixtures.okPreview)
            let s = CommandFieldState(text: "add 3 m3x12", preview: ok, previewText: "add 3 m3x12")
            guard case .acceptSuggestion(let pending) = KeyCommandRouter.route(.tab, state: s) else {
                t.check(false, "tab should accept the suggestion"); return
            }
            t.equal(pending.summary, "+3 M3×10 screw")
            t.equal(pending.forText, "add 3 m3x12")
            t.equal(pending.origin, .suggestion)

            var accepted = s
            accepted.pending = pending
            t.equal(KeyCommandRouter.route(.tab, state: accepted), CommandAction.none, "tab twice is a no-op")
            t.equal(KeyCommandRouter.route(.enter, state: accepted), .commit(text: "add 3 m3x12", intent: pending.intent))

            t.equal(KeyCommandRouter.route(.tab, state: CommandFieldState(text: "x")), CommandAction.none)
            t.equal(KeyCommandRouter.route(.escape, state: s), .hide)
            t.equal(KeyCommandRouter.route(.undo, state: CommandFieldState()), .daemonUndo)
            t.equal(KeyCommandRouter.route(.undo, state: s), .textUndo)
            t.equal(KeyCommandRouter.route(.toggleTotals, state: s), .toggleTotals)
        }
    }

    @MainActor
    static func chipAndFormatChecks(_ t: Runner) {
        t.run("chip") {
            let ok = try decode(Preview.self, Fixtures.okPreview)
            let bad = try decode(Preview.self, Fixtures.errorPreview)
            let warn = PreviewChip.make(state: CommandFieldState(text: "a", preview: ok, previewText: "a"),
                                        askingClaude: false, committing: false)
            t.equal(warn?.tone, .warning)
            t.equal(warn?.title, "+3 M3×12 screw")
            t.equal(warn?.hints, [KeyHint("↩", "add"), KeyHint("⇥", "did you mean M3×10?")])
            t.equal(warn?.hint, "↩ add · ⇥ did you mean M3×10?")
            let err = PreviewChip.make(state: CommandFieldState(text: "f", preview: bad, previewText: "f"),
                                       askingClaude: false, committing: false)
            t.equal(err?.tone, .error)
            t.equal(err?.hint, "↩ ask Claude")
            let asking = PreviewChip.make(state: CommandFieldState(text: "f"), askingClaude: true, committing: false)
            t.equal(asking?.title, "Asking Claude…")
            t.check(PreviewChip.make(state: CommandFieldState(), askingClaude: false, committing: false) == nil)
        }
        t.run("quantity formatting") {
            t.equal(OverlayFormat.quantity(BodyLine(specKey: "k", label: "M3×12 screw", quantity: 3,
                                                    instanceCount: 2, total: 6)),
                    "×3 per body · 2 instances = 6")
            t.equal(OverlayFormat.quantity(BodyLine(specKey: "k", label: "M3×12 screw", quantity: 3,
                                                    instanceCount: 1, total: 3)), "×3")
            let ctx = try decode(OverlayContext.self, Fixtures.fullContext)
            let selected = ctx.selection.body
            t.equal(OverlayFormat.resultMessage("Left motor bracket: +3 M3×12 screw", selected: selected), "+3 M3×12 screw")
            t.equal(OverlayFormat.resultMessage("Bracket: +3 M3×12 screw", selected: selected), "Bracket: +3 M3×12 screw")
            t.equal(OverlayFormat.resultMessage("Left motor bracket: +3 M3×12 screw", selected: nil),
                    "Left motor bracket: +3 M3×12 screw")
            t.equal(OverlayFormat.shortSuggestion("did you mean M3×10?"), "M3×10?")
            t.equal(OverlayFormat.shortSuggestion("Did you mean M4?"), "M4?")
            t.equal(OverlayFormat.shortSuggestion("M3×10"), "M3×10")
            t.equal(OverlayFormat.pendingWrites(1), "1 pending write")
            t.equal(OverlayFormat.pendingWrites(3), "3 pending writes")
        }
    }

    @MainActor
    static func clientChecks(_ t: Runner) async {
        await t.runAsync("401 re-reads the key and retries once") {
            let transport = RecordingTransport([.init(status: 401, body: #"{"error": "bad key"}"#),
                                                .init(status: 200, body: Fixtures.okPreview)])
            let client = DaemonClient(transport: transport, keyProvider: RotatingKeyProvider())
            let preview = try await client.preview(text: "add 3 m3x12")
            t.check(preview.ok)
            let requests = transport.requests
            t.equal(requests.count, 2)
            t.equal(requests.first?.value(forHTTPHeaderField: "X-Daemon-Key"), "old-key")
            t.equal(requests.last?.value(forHTTPHeaderField: "X-Daemon-Key"), "new-key")
            t.equal(requests.last?.url?.absoluteString, "http://127.0.0.1:47820/overlay/preview")
            t.equal(requests.last?.httpMethod, "POST")
            t.equal(requests.last?.timeoutInterval, 1.5)
        }
        await t.runAsync("two 401s become unauthorized") {
            let transport = RecordingTransport([.init(status: 401, body: "{}"), .init(status: 401, body: "{}")])
            let client = DaemonClient(transport: transport, keyProvider: RotatingKeyProvider())
            do {
                _ = try await client.undo()
                t.check(false, "expected a throw")
            } catch let error as DaemonError {
                t.equal(error, .unauthorized)
            }
        }
        await t.runAsync("context query, error bodies, missing key, connection refused") {
            let transport = RecordingTransport([.init(status: 200, body: Fixtures.fullContext),
                                                .init(status: 422, body: #"{"detail": "need one body"}"#)])
            let client = DaemonClient(transport: transport, keyProvider: StaticKeyProvider("k"))
            _ = try await client.context(cached: true)
            t.equal(transport.requests.first?.url?.absoluteString, "http://127.0.0.1:47820/overlay/context?cached=1")
            t.equal(transport.requests.first?.timeoutInterval, 4)
            do {
                _ = try await client.commit(text: "x", intent: .object(["op": .string("clear")]))
                t.check(false, "expected a throw")
            } catch let error as DaemonError {
                t.equal(error, .http(status: 422, message: "need one body"))
            }

            let noKey = DaemonClient(transport: transport, keyProvider: StaticKeyProvider(nil))
            do {
                _ = try await noKey.context(cached: false)
                t.check(false, "expected a throw")
            } catch let error as DaemonError {
                t.equal(error, .keyMissing)
                t.check(error.meansDaemonDown)
            }

            let down = DaemonClient(transport: FailingTransport(code: .cannotConnectToHost),
                                    keyProvider: StaticKeyProvider("k"))
            do {
                _ = try await down.context(cached: true)
                t.check(false, "expected a throw")
            } catch let error as DaemonError {
                t.equal(error, .unreachable)
            }
            let healthy = await down.health()
            t.check(!healthy)
        }
        await t.runAsync("file key provider trims and re-reads") {
            let dir = FileManager.default.temporaryDirectory.appendingPathComponent("overlay-checks-\(UUID().uuidString)")
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            defer { try? FileManager.default.removeItem(at: dir) }
            let file = dir.appendingPathComponent("daemon.key")
            let provider = FileDaemonKeyProvider(url: file)
            t.check(provider.key(reload: false) == nil)
            try "abc123\n".write(to: file, atomically: true, encoding: .utf8)
            t.equal(provider.key(reload: false), "abc123")
            try "def456".write(to: file, atomically: true, encoding: .utf8)
            t.equal(provider.key(reload: false), "abc123", "cached")
            t.equal(provider.key(reload: true), "def456", "reloaded")
        }
    }

    @MainActor
    static func debouncerChecks(_ t: Runner) async {
        await t.runAsync("rapid submits run only the last input") {
            let calls = OSAllocatedUnfairLock(initialState: [String]())
            let debouncer = Debouncer<String, String>(delay: .milliseconds(30)) { input in
                calls.withLock { $0.append(input) }
                return input.uppercased()
            }
            var delivered: [String] = []
            debouncer.onResult = { _, result in
                if case .success(let value) = result { delivered.append(value) }
            }
            debouncer.submit("a")
            debouncer.submit("ab")
            debouncer.submit("abc")
            try await Task.sleep(for: .milliseconds(150))
            t.equal(calls.withLock { $0 }, ["abc"])
            t.equal(delivered, ["ABC"])
        }
        await t.runAsync("in-flight result is dropped when superseded") {
            let debouncer = Debouncer<String, String>(delay: .milliseconds(5)) { input in
                // "slow" ignores cancellation to model a response already on the wire.
                if input == "slow" { try? await Task.sleep(for: .milliseconds(80)) }
                return input
            }
            var delivered: [String] = []
            debouncer.onResult = { _, result in
                if case .success(let value) = result { delivered.append(value) }
            }
            debouncer.submit("slow")
            try await Task.sleep(for: .milliseconds(30)) // "slow" is now in flight
            debouncer.submit("fast")
            try await Task.sleep(for: .milliseconds(150))
            t.equal(delivered, ["fast"])
        }
        await t.runAsync("cancel drops everything; flush skips the delay") {
            let debouncer = Debouncer<String, String>(delay: .milliseconds(20)) { $0 }
            var delivered: [String] = []
            debouncer.onResult = { _, result in
                if case .success(let value) = result { delivered.append(value) }
            }
            debouncer.submit("x")
            debouncer.cancel()
            try await Task.sleep(for: .milliseconds(60))
            t.equal(delivered, [])

            let clock = ContinuousClock()
            let start = clock.now
            let result = await debouncer.flush("now")
            t.check(clock.now - start < .milliseconds(15), "flush should not wait for the delay")
            if case .success(let value)? = result { t.equal(value, "now") } else { t.check(false, "flush result") }
            t.equal(delivered, ["now"])
        }
        await t.runAsync("errors are delivered, cancellations are not") {
            struct Boom: Error {}
            let debouncer = Debouncer<String, String>(delay: .milliseconds(1)) { input in
                if input == "cancel" { throw CancellationError() }
                throw Boom()
            }
            var failures = 0
            debouncer.onResult = { _, result in if case .failure = result { failures += 1 } }
            debouncer.submit("cancel")
            try await Task.sleep(for: .milliseconds(30))
            debouncer.submit("boom")
            try await Task.sleep(for: .milliseconds(30))
            t.equal(failures, 1)
        }
    }
}

struct RequireError: Error {}

/// `#require`-style helper without macros.
@MainActor
func require<T>(_ value: T?, _ t: Runner, file: StaticString = #fileID, line: UInt = #line) throws -> T {
    guard let value else {
        t.check(false, "required value was nil", file: file, line: line)
        throw RequireError()
    }
    return value
}
