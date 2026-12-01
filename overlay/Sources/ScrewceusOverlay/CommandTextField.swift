import AppKit
import OverlayCore
import SwiftUI

/// An AppKit text field, so Enter / Tab / Esc reach the overlay reliably
/// (SwiftUI's TextField lets the field editor eat Tab for focus changes).
struct CommandTextField: NSViewRepresentable {
    var text: String
    var placeholder: String
    var focusRequest: Int
    var onChange: (String) -> Void
    /// Returns true when the key was handled.
    var onKey: (FieldKey) -> Bool

    func makeNSView(context: Context) -> NSTextField {
        let field = NSTextField()
        field.isBordered = false
        field.drawsBackground = false
        field.focusRingType = .none
        field.font = Theme.Fonts.input
        field.textColor = Theme.Palette.text
        field.placeholderAttributedString = NSAttributedString(string: placeholder, attributes: [
            .font: Theme.Fonts.input,
            .foregroundColor: Theme.Palette.tertiaryText,
        ])
        field.usesSingleLineMode = true
        field.cell?.isScrollable = true
        field.cell?.wraps = false
        field.lineBreakMode = .byClipping
        field.delegate = context.coordinator
        field.setContentHuggingPriority(.defaultLow, for: .horizontal)
        return field
    }

    func updateNSView(_ field: NSTextField, context: Context) {
        context.coordinator.parent = self
        if field.stringValue != text {
            field.stringValue = text
        }
        if context.coordinator.lastFocusRequest != focusRequest {
            context.coordinator.lastFocusRequest = focusRequest
            Task { @MainActor in
                field.window?.makeFirstResponder(field)
                field.currentEditor()?.selectedRange = NSRange(location: field.stringValue.utf16.count, length: 0)
                (field.currentEditor() as? NSTextView)?.insertionPointColor = Theme.Palette.caret
            }
        }
    }

    func makeCoordinator() -> Coordinator {
        Coordinator(parent: self)
    }

    @MainActor
    final class Coordinator: NSObject, NSTextFieldDelegate {
        var parent: CommandTextField
        var lastFocusRequest = -1

        init(parent: CommandTextField) {
            self.parent = parent
        }

        func controlTextDidBeginEditing(_ notification: Notification) {
            guard let editor = notification.userInfo?["NSFieldEditor"] as? NSTextView else { return }
            editor.allowsUndo = true
            editor.insertionPointColor = Theme.Palette.caret
        }

        func controlTextDidChange(_ notification: Notification) {
            guard let field = notification.object as? NSTextField else { return }
            parent.onChange(field.stringValue)
        }

        func control(_ control: NSControl, textView: NSTextView, doCommandBy selector: Selector) -> Bool {
            switch selector {
            case #selector(NSResponder.insertNewline(_:)):
                return parent.onKey(.enter)
            case #selector(NSResponder.insertTab(_:)):
                return parent.onKey(.tab)
            case #selector(NSResponder.cancelOperation(_:)):
                return parent.onKey(.escape)
            default:
                return false
            }
        }
    }
}
