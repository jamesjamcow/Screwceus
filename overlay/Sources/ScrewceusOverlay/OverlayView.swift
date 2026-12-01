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

struct OverlayContent: View {
    let model: OverlayModel

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HeaderView(model: model)
            switch model.connection {
            case .daemonDown(let message):
                DaemonDownView(message: message) { model.retry() }
            case .unknown where model.context == nil:
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text("Connecting to the Screwceus daemon…").foregroundStyle(.secondary)
                }
            default:
                ServiceWarningsView(model: model)
                SelectionView(model: model)
                CommandSection(model: model)
                if let toast = model.toast {
                    ToastView(toast: toast, onUndo: { model.undo() }, onDismiss: { model.dismissToast() })
                }
                IssuesTray(model: model)
                TotalsSection(model: model)
            }
        }
        .padding(14)
        .overlay(
            RoundedRectangle(cornerRadius: OverlayLayout.cornerRadius)
                .strokeBorder(Color.primary.opacity(0.12), lineWidth: 1)
        )
    }
}

// MARK: - Header

struct HeaderView: View {
    let model: OverlayModel

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 8) {
                    Text(title)
                        .font(.headline)
                        .lineLimit(1)
                        .truncationMode(.middle)
                    if let status = model.context?.selection.body?.status {
                        StatusBadge(status: status)
                    }
                }
                if let subtitle {
                    Text(subtitle)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                        .truncationMode(.middle)
                }
            }
            Spacer(minLength: 0)
            Button {
                model.hidePanel()
            } label: {
                Image(systemName: "xmark")
                    .font(.system(size: 10, weight: .bold))
                    .foregroundStyle(.secondary)
                    .frame(width: 18, height: 18)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .help("Hide (Esc or double-⌘)")
        }
        .background(WindowDragArea())
    }

    private var title: String {
        guard let ctx = model.context else { return "Screwceus" }
        if let body = ctx.selection.body { return OverlayFormat.bodyTitle(body) }
        switch ctx.selection.kind {
        case .multiple: return "Several bodies selected"
        case .external: return "External reference"
        default: return ctx.document == nil ? "Screwceus" : "No body selected"
        }
    }

    private var subtitle: String? {
        guard let ctx = model.context else { return nil }
        var parts: [String] = []
        if let document = ctx.document { parts.append(document.name) }
        if let project = ctx.project, project.name != ctx.document?.name { parts.append(project.name) }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }
}

struct StatusBadge: View {
    let status: BodyStatus

    var body: some View {
        Text(status.rawValue)
            .font(.caption2.weight(.semibold))
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .foregroundStyle(color)
            .background(color.opacity(0.15), in: Capsule())
    }

    private var color: Color {
        switch status {
        case .live: return .green
        case .untracked: return .secondary
        case .missing: return .orange
        case .retired: return .gray
        case .unknown: return .secondary
        }
    }
}

/// Lets the user drag the borderless panel by its header.
struct WindowDragArea: NSViewRepresentable {
    final class DragView: NSView {
        override func mouseDown(with event: NSEvent) {
            window?.performDrag(with: event)
        }
    }

    func makeNSView(context: Context) -> DragView { DragView() }
    func updateNSView(_ view: DragView, context: Context) {}
}

// MARK: - Service warnings

struct ServiceWarningsView: View {
    let model: OverlayModel

    var body: some View {
        let rows = warnings
        if !rows.isEmpty {
            VStack(alignment: .leading, spacing: 4) {
                ForEach(rows, id: \.text) { row in
                    HStack(spacing: 6) {
                        Image(systemName: row.icon)
                            .foregroundStyle(row.tint)
                            .frame(width: 14)
                        Text(row.text)
                            .font(.callout)
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 0)
                        if row.showsConnect {
                            Button("Connect") { model.connect() }
                                .controlSize(.small)
                        }
                    }
                }
            }
        }
    }

    private struct Row {
        var icon: String
        var text: String
        var tint: Color
        var showsConnect = false
    }

    private var warnings: [Row] {
        var rows: [Row] = []
        if case .error(let message) = model.connection {
            rows.append(Row(icon: "exclamationmark.circle", text: message, tint: .red))
        }
        guard let ctx = model.context else { return rows }
        switch ctx.service.fusion {
        case .unavailable:
            rows.append(Row(icon: "bolt.horizontal.circle", text: "Fusion 360 isn't reachable — is the Screwceus add-in running?", tint: .orange))
        case .busy:
            rows.append(Row(icon: "hourglass", text: "Fusion is busy — retrying", tint: .orange))
        default: break
        }
        switch ctx.service.backend {
        case .offline:
            rows.append(Row(icon: "icloud.slash", text: "Screwceus server offline — changes are queued", tint: .orange))
        case .unauthenticated:
            if let login = model.login {
                rows.append(Row(icon: "key", text: "Confirm code \(login.userCode) in your browser", tint: .blue))
            } else {
                rows.append(Row(icon: "person.crop.circle.badge.exclamationmark", text: "Not connected to your Screwceus account",
                                tint: .orange, showsConnect: true))
            }
        default: break
        }
        if let error = model.loginError {
            rows.append(Row(icon: "exclamationmark.circle", text: "Connect failed: \(error)", tint: .red))
        }
        if ctx.service.pendingWrites > 0 {
            rows.append(Row(icon: "tray.and.arrow.up", text: OverlayFormat.pendingWrites(ctx.service.pendingWrites), tint: .secondary))
        }
        if let document = ctx.document, document.documentId == nil {
            rows.append(Row(icon: "square.and.arrow.down", text: "Save the document to start tracking fasteners", tint: .orange))
        }
        return rows
    }
}

// MARK: - Selection / lines

struct SelectionView: View {
    let model: OverlayModel

    var body: some View {
        if let ctx = model.context {
            if let body = ctx.selection.body, ctx.selection.kind == .body {
                LinesView(selected: body, busy: model.isBusy) { fix in model.applyDriftFix(fix) }
            } else {
                Text(hint(for: ctx))
                    .foregroundStyle(.secondary)
                    .font(.callout)
            }
        }
    }

    private func hint(for ctx: OverlayContext) -> String {
        if ctx.document == nil { return "Open a design in Fusion 360" }
        switch ctx.selection.kind {
        case .none: return "Select a body in Fusion 360"
        case .multiple: return "Select a single body to edit its fasteners"
        case .external: return "This body belongs to an external reference and is read-only"
        default: return "Select a body in Fusion 360"
        }
    }
}

struct LinesView: View {
    let selected: SelectedBody
    let busy: Bool
    let onFix: (DriftFix) -> Void

    var body: some View {
        if selected.lines.isEmpty {
            Text("No fasteners yet — type below")
                .foregroundStyle(.secondary)
                .font(.callout)
        } else {
            VStack(alignment: .leading, spacing: 6) {
                ForEach(selected.lines) { line in
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(alignment: .firstTextBaseline) {
                            Text(line.label)
                            Spacer(minLength: 8)
                            Text(OverlayFormat.quantity(line))
                                .monospacedDigit()
                                .foregroundStyle(.secondary)
                        }
                        if let drift = line.drift {
                            HStack(spacing: 6) {
                                Image(systemName: "exclamationmark.triangle.fill")
                                    .foregroundStyle(.orange)
                                    .font(.caption)
                                Text(drift)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                Spacer(minLength: 0)
                                if let fix = line.driftFix {
                                    Button(fix.label) { onFix(fix) }
                                        .controlSize(.small)
                                        .disabled(busy)
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

// MARK: - Command field + chip

struct CommandSection: View {
    let model: OverlayModel

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Image(systemName: "chevron.right")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(.secondary)
                CommandTextField(
                    text: model.field.text,
                    placeholder: "add 3 m3x12 · set 2 m4 inserts · remove m3 nuts",
                    focusRequest: model.focusRequest,
                    onChange: { model.textChanged($0) },
                    onKey: { model.handle($0) }
                )
                .frame(height: 22)
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 7)
            .background(Color.primary.opacity(0.06), in: RoundedRectangle(cornerRadius: 8))

            if let chip = model.chip {
                ChipView(chip: chip)
            }
        }
    }
}

struct ChipView: View {
    let chip: PreviewChip

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            icon
            VStack(alignment: .leading, spacing: 2) {
                Text(chip.title)
                    .font(.callout.weight(.medium))
                    .fixedSize(horizontal: false, vertical: true)
                ForEach(chip.details, id: \.self) { detail in
                    Text(detail)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer(minLength: 0)
            if let hint = chip.hint {
                Text(hint)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .background(tint.opacity(0.14), in: RoundedRectangle(cornerRadius: 8))
    }

    private var tint: Color {
        switch chip.tone {
        case .ok: return .green
        case .warning: return .orange
        case .error: return .red
        case .working, .neutral: return .secondary
        }
    }

    @ViewBuilder private var icon: some View {
        switch chip.tone {
        case .working: ProgressView().controlSize(.small)
        case .ok: Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
        case .warning: Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
        case .error: Image(systemName: "xmark.octagon.fill").foregroundStyle(.red)
        case .neutral: Image(systemName: "info.circle").foregroundStyle(.secondary)
        }
    }
}

struct ToastView: View {
    let toast: OverlayModel.Toast
    let onUndo: () -> Void
    let onDismiss: () -> Void

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: toast.ok ? (toast.pending ? "clock.arrow.circlepath" : "checkmark") : "exclamationmark.circle")
                .foregroundStyle(toast.ok ? (toast.pending ? Color.orange : Color.green) : Color.red)
            Text(toast.message)
                .font(.callout)
                .lineLimit(2)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
            if toast.canUndo {
                Button("Undo", action: onUndo)
                    .controlSize(.small)
                    .help("Undo (⌘Z with an empty field)")
            }
            Button(action: onDismiss) {
                Image(systemName: "xmark").font(.system(size: 9, weight: .bold)).foregroundStyle(.secondary)
            }
            .buttonStyle(.plain)
        }
    }
}

// MARK: - Issues

struct IssuesTray: View {
    let model: OverlayModel

    var body: some View {
        let issues = model.context?.issues ?? []
        if !issues.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
                Button {
                    model.showIssues.toggle()
                } label: {
                    HStack(spacing: 6) {
                        Image(systemName: model.showIssues ? "chevron.down" : "chevron.right")
                            .font(.system(size: 10, weight: .semibold))
                        Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
                        Text(issues.count == 1 ? "1 issue" : "\(issues.count) issues")
                        Spacer(minLength: 0)
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)

                if model.showIssues {
                    let list = VStack(alignment: .leading, spacing: 10) {
                        ForEach(issues) { issue in
                            IssueRow(issue: issue, busy: model.isBusy) { action in
                                model.resolve(issue: issue, action: action)
                            }
                        }
                    }
                    if issues.count > 4 {
                        ScrollView { list }.frame(height: 260)
                    } else {
                        list
                    }
                }
            }
        }
    }
}

struct IssueRow: View {
    let issue: Issue
    let busy: Bool
    let onAction: (IssueAction) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(issue.message)
                .font(.callout)
                .fixedSize(horizontal: false, vertical: true)
            FlowButtons(actions: issue.actions, busy: busy, onAction: onAction)
        }
        .padding(.leading, 20)
    }
}

/// Issue action buttons; wraps onto extra rows when they don't fit.
struct FlowButtons: View {
    let actions: [IssueAction]
    let busy: Bool
    let onAction: (IssueAction) -> Void

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 6) { buttons }
            VStack(alignment: .leading, spacing: 4) { buttons }
        }
    }

    @ViewBuilder private var buttons: some View {
        ForEach(Array(actions.enumerated()), id: \.offset) { _, action in
            Button(action.label) { onAction(action) }
                .controlSize(.small)
                .disabled(busy)
        }
    }
}

// MARK: - Totals

struct TotalsSection: View {
    let model: OverlayModel

    var body: some View {
        if let ctx = model.context, ctx.project != nil || !ctx.bom.isEmpty {
            VStack(alignment: .leading, spacing: 6) {
                Button {
                    model.showTotals.toggle()
                } label: {
                    HStack(spacing: 6) {
                        Image(systemName: model.showTotals ? "chevron.down" : "chevron.right")
                            .font(.system(size: 10, weight: .semibold))
                        Text("Project totals")
                        Spacer(minLength: 0)
                        Text("⌘B").font(.caption).foregroundStyle(.tertiary)
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)

                if model.showTotals {
                    if ctx.bom.isEmpty {
                        Text("No fasteners in this project yet")
                            .font(.callout)
                            .foregroundStyle(.secondary)
                            .padding(.leading, 20)
                    } else {
                        let rows = VStack(alignment: .leading, spacing: 3) {
                            ForEach(ctx.bom) { line in
                                HStack {
                                    Text(line.label)
                                    Spacer()
                                    Text("\(line.total)").monospacedDigit().foregroundStyle(.secondary)
                                }
                                .font(.callout)
                            }
                        }
                        .padding(.leading, 20)
                        if ctx.bom.count > 10 {
                            ScrollView { rows }.frame(height: 200)
                        } else {
                            rows
                        }
                    }
                }
            }
        }
    }
}

// MARK: - Daemon down

struct DaemonDownView: View {
    let message: String
    let onRetry: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(message, systemImage: "bolt.slash")
                .font(.callout.weight(.medium))
            Text("Start it in Terminal:")
                .font(.caption)
                .foregroundStyle(.secondary)
            CommandRow(command: "screwceus-local serve")
            Text("or install it to start at login:")
                .font(.caption)
                .foregroundStyle(.secondary)
            CommandRow(command: "screwceus-local install-agent")
            Button("Retry", action: onRetry)
                .controlSize(.small)
        }
    }
}

struct CommandRow: View {
    let command: String

    var body: some View {
        HStack {
            Text(command)
                .font(.system(.callout, design: .monospaced))
                .textSelection(.enabled)
            Spacer(minLength: 0)
            Button {
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(command, forType: .string)
            } label: {
                Image(systemName: "doc.on.doc")
            }
            .buttonStyle(.plain)
            .help("Copy")
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 5)
        .background(Color.primary.opacity(0.06), in: RoundedRectangle(cornerRadius: 6))
    }
}
