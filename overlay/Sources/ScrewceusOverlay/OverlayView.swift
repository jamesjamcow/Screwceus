import AppKit
import OverlayCore
import SwiftUI

/// Root of the panel. Reports its natural height so the panel can size itself.
struct OverlayRootView: View {
    let model: OverlayModel
    let onSize: (CGSize) -> Void

    var body: some View {
        VStack(spacing: 0) {
            OverlayContent(model: model)
                .frame(width: OverlayLayout.width, alignment: .topLeading)
                .fixedSize(horizontal: false, vertical: true)
                .onGeometryChange(for: CGSize.self, of: { $0.size }, action: { size in
                    onSize(size)
                })
            Spacer(minLength: 0)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
    }
}

/// The whole panel is text on one surface: a large input with its preview, the
/// selected body's lines, and one faint footer line. Whitespace separates the
/// sections; there are no cards, pills, badges or dividers.
struct OverlayContent: View {
    let model: OverlayModel
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.sectionGap) {
            CommandSection(model: model)
            switch model.connection {
            case .daemonDown(let message):
                DaemonDownView(message: message) { model.retry() }
            case .unknown where model.context == nil:
                ShimmerText(text: "Connecting…", font: Theme.Fonts.secondary)
            default:
                if let ctx = model.context {
                    SelectionSection(context: ctx, busy: model.isBusy) { fix in model.applyDriftFix(fix) }
                }
                FooterSection(model: model)
            }
        }
        .padding(.horizontal, Theme.inset)
        .padding(.top, 24)
        .padding(.bottom, 24)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(WindowDragArea())
        .background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.panelRadius, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: Theme.panelRadius, style: .continuous)
                .strokeBorder(Theme.border, lineWidth: 1)
        )
        .clipShape(RoundedRectangle(cornerRadius: Theme.panelRadius, style: .continuous))
        .animation(Theme.layout(reduceMotion: reduceMotion), value: LayoutKey(model: model))
    }
}

/// Everything whose change resizes the panel. Changes to it animate.
private struct LayoutKey: Hashable {
    var chip: PreviewChip?
    var toast: UUID?
    var showIssues: Bool
    var showTotals: Bool
    var connection: OverlayModel.Connection
    var context: OverlayContext?
    var login: String?
    var loginError: String?

    @MainActor init(model: OverlayModel) {
        chip = model.chip
        toast = model.toast?.id
        showIssues = model.showIssues
        showTotals = model.showTotals
        connection = model.connection
        context = model.context
        login = model.login?.userCode
        loginError = model.loginError
    }
}

/// Lets the user drag the borderless panel by any part that isn't a control.
struct WindowDragArea: NSViewRepresentable {
    final class DragView: NSView {
        override func mouseDown(with event: NSEvent) {
            window?.performDrag(with: event)
        }
    }

    func makeNSView(context: Context) -> DragView { DragView() }
    func updateNSView(_ view: DragView, context: Context) {}
}

// MARK: - Command

struct CommandSection: View {
    let model: OverlayModel

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            CommandTextField(
                text: model.field.text,
                placeholder: "add 3 m3x12",
                focusRequest: model.focusRequest,
                onChange: { model.textChanged($0) },
                onKey: { model.handle($0) }
            )
            .frame(height: 32)

            if let chip = model.chip {
                PreviewLine(chip: chip)
                    .transition(.opacity)
            }
            // A result shows once the field is clear. A failure also shows over
            // a preview, because the field keeps its text when a commit fails.
            if let toast = model.toast, model.chip == nil || !toast.ok {
                ResultLine(toast: toast, selected: model.context?.selection.body) { model.undo() }
                    .transition(.opacity)
            }
        }
    }
}

/// What the typed command will do, in one line. Enter is implied; only keys
/// that do something less obvious (Tab for a suggestion, Enter to ask Claude)
/// are named, faintly, on the right. One warning at most, below.
struct PreviewLine: View {
    let chip: PreviewChip

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline, spacing: 16) {
                title
                Spacer(minLength: 0)
                ForEach(hints, id: \.self) { hint in
                    Text("\(OverlayFormat.shortSuggestion(hint.label))  \(hint.key)")
                        .font(Theme.Fonts.secondary)
                        .foregroundStyle(Theme.tertiaryText)
                        .lineLimit(1)
                        .fixedSize()
                }
            }
            if chip.tone == .warning || chip.tone == .error, let detail = chip.details.first {
                Text(detail)
                    .font(Theme.Fonts.secondary)
                    .foregroundStyle(Theme.tertiaryText)
                    .lineLimit(1)
            }
        }
    }

    private var hints: [KeyHint] {
        chip.hints.filter { !($0.key == "↩" && ($0.label == "add" || $0.label == "commit")) }
    }

    @ViewBuilder private var title: some View {
        if chip.tone == .working {
            ShimmerText(text: chip.title)
        } else {
            Text(chip.title)
                .font(Theme.Fonts.primary)
                .foregroundStyle(color)
                .lineLimit(2)
        }
    }

    private var color: Color {
        switch chip.tone {
        case .warning: Theme.warning
        case .error: Theme.error
        case .ok, .neutral, .working: Theme.text
        }
    }
}

/// The result of the last action, with Undo when it can be undone.
struct ResultLine: View {
    let toast: OverlayModel.Toast
    let selected: SelectedBody?
    let onUndo: () -> Void

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 16) {
            Text(OverlayFormat.resultMessage(toast.message, selected: selected))
                .font(Theme.Fonts.primary)
                .foregroundStyle(toast.ok ? Theme.secondaryText : Theme.error)
                .lineLimit(2)
            Spacer(minLength: 0)
            if toast.canUndo {
                Button("Undo", action: onUndo)
                    .buttonStyle(.textLink(Theme.tertiaryText))
                    .font(Theme.Fonts.secondary)
                    .help("Undo (⌘Z with an empty field)")
            }
        }
    }
}

// MARK: - Selection

/// The selected body's name, faintly, and its fastener lines.
struct SelectionSection: View {
    let context: OverlayContext
    let busy: Bool
    let onFix: (DriftFix) -> Void

    var body: some View {
        if let body = context.selection.body, context.selection.kind == .body {
            VStack(alignment: .leading, spacing: 12) {
                Text(heading(body))
                    .font(Theme.Fonts.secondary)
                    .foregroundStyle(Theme.tertiaryText)
                    .lineLimit(1)
                    .truncationMode(.middle)
                if body.lines.isEmpty {
                    Text("No fasteners yet")
                        .font(Theme.Fonts.primary)
                        .foregroundStyle(Theme.tertiaryText)
                } else {
                    VStack(alignment: .leading, spacing: 10) {
                        ForEach(body.lines) { line in
                            LineRow(line: line, busy: busy, onFix: onFix)
                        }
                    }
                }
            }
        } else {
            Text(hint)
                .font(Theme.Fonts.primary)
                .foregroundStyle(Theme.tertiaryText)
        }
    }

    /// "Left motor bracket — Body1", plus the status when it isn't live.
    private func heading(_ body: SelectedBody) -> String {
        let title = OverlayFormat.bodyTitle(body)
        switch body.status {
        case .live, .unknown: return title
        default: return "\(title) · \(body.status.rawValue)"
        }
    }

    private var hint: String {
        if context.document == nil { return "Open a design in Fusion" }
        switch context.selection.kind {
        case .multiple: return "Select one body"
        case .external: return "External reference — read-only"
        default: return "Select a body"
        }
    }
}

/// One fastener line: label and total. The per-instance breakdown and the hole
/// change behind a drift fix are tooltips; the fix itself is a word in amber.
struct LineRow: View {
    let line: BodyLine
    let busy: Bool
    let onFix: (DriftFix) -> Void

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 16) {
            Text(line.label)
                .font(Theme.Fonts.primary)
                .foregroundStyle(Theme.text)
                .help(OverlayFormat.quantity(line))
            Spacer(minLength: 0)
            if let fix = line.driftFix {
                Button(fix.label) { onFix(fix) }
                    .buttonStyle(.textLink(Theme.warning))
                    .font(Theme.Fonts.secondary)
                    .disabled(busy)
                    .help(line.drift ?? fix.label)
            } else if let drift = line.drift {
                Circle()
                    .fill(Theme.warning)
                    .frame(width: 6, height: 6)
                    .help(drift)
            }
            Text("\(line.total)")
                .font(Theme.Fonts.primary)
                .monospacedDigit()
                .foregroundStyle(Theme.secondaryText)
                .help(OverlayFormat.quantity(line))
        }
    }
}

// MARK: - Footer

/// One faint line: service problems and issues on the left, totals on the
/// right. Issues and totals expand below it as plain text.
struct FooterSection: View {
    let model: OverlayModel

    var body: some View {
        let items = FooterItem.items(for: model)
        let issues = model.context?.issues ?? []
        let hasTotals = model.context.map { $0.project != nil || !$0.bom.isEmpty } ?? false
        if !items.isEmpty || !issues.isEmpty || hasTotals {
            VStack(alignment: .leading, spacing: 18) {
                HStack(alignment: .firstTextBaseline, spacing: 18) {
                    ForEach(items, id: \.self) { item in
                        FooterItemView(item: item, model: model)
                    }
                    if !issues.isEmpty {
                        Button(issues.count == 1 ? "1 issue" : "\(issues.count) issues") {
                            model.showIssues.toggle()
                        }
                        .buttonStyle(.textLink(model.showIssues ? Theme.text : Theme.warning))
                    }
                    Spacer(minLength: 0)
                    if hasTotals {
                        Button("Totals") { model.showTotals.toggle() }
                            .buttonStyle(.textLink(model.showTotals ? Theme.text : Theme.tertiaryText))
                            .help("Project totals (⌘B)")
                    }
                }
                .font(Theme.Fonts.secondary)

                if model.showIssues && !issues.isEmpty {
                    IssueList(issues: issues, busy: model.isBusy) { issue, action in
                        model.resolve(issue: issue, action: action)
                    }
                    .transition(.opacity)
                }
                if model.showTotals, let ctx = model.context {
                    TotalsList(bom: ctx.bom)
                        .transition(.opacity)
                }
            }
        }
    }
}

/// A short status word for the footer, with the full explanation as a tooltip.
struct FooterItem: Hashable {
    enum Action: Hashable { case connect }

    var text: String
    var help: String
    var isProblem = true
    var action: Action?

    @MainActor static func items(for model: OverlayModel) -> [FooterItem] {
        var items: [FooterItem] = []
        if case .error(let message) = model.connection {
            items.append(FooterItem(text: message, help: message))
        }
        guard let ctx = model.context else { return items }
        switch ctx.service.fusion {
        case .unavailable:
            items.append(FooterItem(text: "Fusion not connected", help: "Is the Screwceus add-in running in Fusion 360?"))
        case .busy:
            items.append(FooterItem(text: "Fusion busy", help: "Fusion is busy. Retrying."))
        default: break
        }
        switch ctx.service.backend {
        case .offline:
            items.append(FooterItem(text: "Offline", help: "The Screwceus server is offline. Changes are queued."))
        case .unauthenticated:
            if let login = model.login {
                items.append(FooterItem(text: "Code \(login.userCode)", help: "Confirm this code in your browser", isProblem: false))
            } else {
                items.append(FooterItem(text: "Sign in", help: "Connect your Screwceus account", action: .connect))
            }
        default: break
        }
        if let error = model.loginError {
            items.append(FooterItem(text: "Sign-in failed", help: error))
        }
        if ctx.service.pendingWrites > 0 {
            items.append(FooterItem(text: "\(ctx.service.pendingWrites) queued",
                                    help: OverlayFormat.pendingWrites(ctx.service.pendingWrites), isProblem: false))
        }
        if let document = ctx.document, document.documentId == nil {
            items.append(FooterItem(text: "Unsaved", help: "Save the document to start tracking fasteners"))
        }
        return items
    }
}

struct FooterItemView: View {
    let item: FooterItem
    let model: OverlayModel

    var body: some View {
        let color = item.isProblem ? Theme.warning : Theme.tertiaryText
        Group {
            switch item.action {
            case .connect:
                Button(item.text) { model.connect() }
                    .buttonStyle(.textLink(Theme.info))
            case nil:
                Text(item.text)
                    .foregroundStyle(color)
                    .lineLimit(1)
                    .truncationMode(.tail)
            }
        }
        .help(item.help)
    }
}

/// Issues as plain text, each with its actions as words. The first action is
/// the suggested one.
struct IssueList: View {
    let issues: [Issue]
    let busy: Bool
    let onAction: (Issue, IssueAction) -> Void

    var body: some View {
        let list = VStack(alignment: .leading, spacing: 16) {
            ForEach(issues) { issue in
                VStack(alignment: .leading, spacing: 6) {
                    Text(issue.message)
                        .font(Theme.Fonts.primary)
                        .foregroundStyle(Theme.secondaryText)
                        .fixedSize(horizontal: false, vertical: true)
                    HStack(spacing: 18) {
                        ForEach(Array(issue.actions.enumerated()), id: \.offset) { index, action in
                            Button(action.label) { onAction(issue, action) }
                                .buttonStyle(.textLink(index == 0 ? Theme.text : Theme.tertiaryText))
                                .disabled(busy)
                        }
                    }
                    .font(Theme.Fonts.secondary)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        if issues.count > 4 {
            ScrollView { list }.frame(height: 280)
        } else {
            list
        }
    }
}

struct TotalsList: View {
    let bom: [BomTotal]

    var body: some View {
        if bom.isEmpty {
            Text("No fasteners in this project yet")
                .font(Theme.Fonts.primary)
                .foregroundStyle(Theme.tertiaryText)
        } else {
            let rows = VStack(alignment: .leading, spacing: 10) {
                ForEach(bom) { line in
                    HStack(alignment: .firstTextBaseline) {
                        Text(line.label)
                        Spacer()
                        Text("\(line.total)").monospacedDigit()
                    }
                    .font(Theme.Fonts.primary)
                    .foregroundStyle(Theme.secondaryText)
                }
            }
            if bom.count > 10 {
                ScrollView { rows }.frame(height: 260)
            } else {
                rows
            }
        }
    }
}

// MARK: - Daemon down

struct DaemonDownView: View {
    let message: String
    let onRetry: () -> Void
    private let command = "screwceus-local serve"

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(message)
                .font(Theme.Fonts.primary)
                .foregroundStyle(Theme.secondaryText)
                .fixedSize(horizontal: false, vertical: true)
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text("Run")
                    .font(Theme.Fonts.secondary)
                    .foregroundStyle(Theme.tertiaryText)
                Button(command) {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(command, forType: .string)
                }
                .buttonStyle(.textLink(Theme.text))
                .font(Theme.Fonts.mono)
                .help("Copy")
                Spacer(minLength: 0)
                Button("Retry", action: onRetry)
                    .buttonStyle(.textLink(Theme.tertiaryText))
                    .font(Theme.Fonts.secondary)
            }
        }
    }
}
