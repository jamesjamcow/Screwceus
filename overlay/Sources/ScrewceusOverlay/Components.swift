import SwiftUI

// Small building blocks shared by the overlay's sections.

/// A button that is just text: no fill, no border. Dims while pressed.
struct TextLinkStyle: ButtonStyle {
    var color: Color = Theme.secondaryText
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .foregroundStyle(color)
            .lineLimit(1)
            .contentShape(Rectangle())
            .opacity(isEnabled ? (configuration.isPressed ? 0.55 : 1) : 0.4)
    }
}

extension ButtonStyle where Self == TextLinkStyle {
    static func textLink(_ color: Color = Theme.secondaryText) -> TextLinkStyle { TextLinkStyle(color: color) }
}

/// Text with a light band sweeping across it: the "working" state, in place of
/// a spinner. Plain tertiary text when Reduce Motion is on.
struct ShimmerText: View {
    let text: String
    var font: Font = Theme.Fonts.primary
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    // A plain State value: the Command Line Tools have no SwiftUI macro plugin for @State.
    private let phaseState = State<CGFloat>(initialValue: -1)
    private var phase: CGFloat {
        get { phaseState.wrappedValue }
        nonmutating set { phaseState.wrappedValue = newValue }
    }

    var body: some View {
        let label = Text(text).font(font)
        if reduceMotion {
            label.foregroundStyle(Theme.tertiaryText)
        } else {
            label
                .foregroundStyle(Theme.tertiaryText)
                .overlay {
                    label
                        .foregroundStyle(Theme.text)
                        .mask {
                            GeometryReader { geo in
                                LinearGradient(colors: [.clear, .white, .clear],
                                               startPoint: .leading, endPoint: .trailing)
                                    .frame(width: geo.size.width * 0.6)
                                    .offset(x: phase * geo.size.width * 1.3)
                            }
                        }
                }
                .onAppear {
                    phase = -0.6
                    withAnimation(.linear(duration: 1.3).repeatForever(autoreverses: false)) { phase = 1 }
                }
        }
    }
}
