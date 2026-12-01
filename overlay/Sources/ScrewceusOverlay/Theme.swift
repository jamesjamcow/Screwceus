import AppKit
import SwiftUI

/// Design tokens for the overlay. Minimal: one surface, three text weights, and
/// colour only on text that needs attention (amber) or failed (wine). Every
/// colour adapts to the panel's light or dark appearance. The palette follows
/// Wispr Flow's ink `#1A1A1A` and cream `#FFFFEB`.
@MainActor
enum Theme {
    // MARK: Colours

    /// Panel background: ink in dark mode, cream in light mode.
    static let surface = Color(nsColor: Palette.surface)
    /// The panel's hairline border, so it separates from the CAD viewport.
    static let border = Color(nsColor: Palette.border)

    static let text = Color(nsColor: Palette.text)
    static let secondaryText = Color(nsColor: Palette.secondaryText)
    static let tertiaryText = Color(nsColor: Palette.tertiaryText)

    static let warning = Color(nsColor: Palette.warning)
    static let error = Color(nsColor: Palette.error)
    static let info = Color(nsColor: Palette.info)

    // MARK: Layout

    static let panelRadius: CGFloat = 20
    /// Side padding of every section.
    static let inset: CGFloat = 28
    /// Whitespace between sections; there are no dividers.
    static let sectionGap: CGFloat = 26

    // MARK: Type (SF Pro)

    enum Fonts {
        static var input: NSFont { .systemFont(ofSize: 24) }
        /// The preview, results and fastener lines.
        static let primary = Font.system(size: 16)
        /// Labels above and below: the body name, warnings, the footer.
        static let secondary = Font.system(size: 13)
        static let mono = Font.system(size: 13, design: .monospaced)
    }

    // MARK: Motion

    /// Layout changes: a quick spring that settles without a visible bounce.
    static func layout(reduceMotion: Bool) -> Animation {
        reduceMotion ? .easeOut(duration: 0.12) : .spring(response: 0.32, dampingFraction: 0.86)
    }

    /// How long a panel shrink waits before resizing the window, so the content
    /// can animate inside the larger window instead of being clipped.
    static let shrinkDelay: Duration = .milliseconds(340)

    // MARK: Palette

    enum Palette {
        static let surface = NSColor.adaptive(light: 0xFCFBF4, dark: 0x1A1A1A)
        static let border = NSColor.adaptive(light: 0x1A1A1A, dark: 0xFFFFEB, lightAlpha: 0.10, darkAlpha: 0.12)

        static let text = NSColor.adaptive(light: 0x1A1A1A, dark: 0xFFFFEB)
        static let secondaryText = NSColor.adaptive(light: 0x1A1A1A, dark: 0xFFFFEB, lightAlpha: 0.58, darkAlpha: 0.58)
        static let tertiaryText = NSColor.adaptive(light: 0x1A1A1A, dark: 0xFFFFEB, lightAlpha: 0.36, darkAlpha: 0.36)
        /// Caret colour in the command field.
        static let caret = NSColor.adaptive(light: 0x0A7A55, dark: 0x6FD6A8)

        static let warning = NSColor.adaptive(light: 0x9A5200, dark: 0xFFB867)
        static let error = NSColor.adaptive(light: 0x9B2340, dark: 0xFF8FA3)
        static let info = NSColor.adaptive(light: 0x2D62FF, dark: 0x93ACFF)
    }
}

extension NSColor {
    /// A colour that resolves to `light` or `dark` with the drawing appearance.
    static func adaptive(light: UInt32, dark: UInt32, lightAlpha: CGFloat = 1, darkAlpha: CGFloat = 1) -> NSColor {
        NSColor(name: nil) { appearance in
            let isDark = appearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua
            return isDark ? NSColor(hex: dark, alpha: darkAlpha) : NSColor(hex: light, alpha: lightAlpha)
        }
    }

    convenience init(hex: UInt32, alpha: CGFloat = 1) {
        self.init(srgbRed: CGFloat((hex >> 16) & 0xFF) / 255,
                  green: CGFloat((hex >> 8) & 0xFF) / 255,
                  blue: CGFloat(hex & 0xFF) / 255,
                  alpha: alpha)
    }
}
