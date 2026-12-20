import SwiftUI

/// The layer that floats over content is Liquid Glass with Nova's purple in it. `strength` is how much of the purple
/// covers what is behind: more where words must be read over any picture. The colour lies on the glass and not in its
/// tint, because the system greys a tint out in a window that is not the active one, and most of these never are.
private struct NovaGlass<S: InsettableShape>: ViewModifier {
    let shape: S
    let strength: Double
    let isInteractive: Bool
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorSchemeContrast) private var contrast
    @Environment(\.isSolid) private var isSolid

    func body(content: Content) -> some View {
        if reduceTransparency || isSolid {
            content.background {
                shape.fill(Palette.glass).strokeBorder(Palette.line2, lineWidth: 1)
                    .shadow(color: Palette.shadow.opacity(0.22), radius: 10, y: 4)
            }
        } else {
            content.background(Palette.glass.opacity(contrast == .increased ? max(strength, 0.94) : strength), in: shape)
                .glassEffect(.regular.interactive(isInteractive), in: shape)
        }
    }
}

extension View {
    func novaGlass(_ shape: some InsettableShape, strength: Double = 0.6, isInteractive: Bool = false) -> some View {
        modifier(NovaGlass(shape: shape, strength: strength, isInteractive: isInteractive))
    }
}

/// Development: draws as with Reduce Transparency, which a picture cannot turn on.
private nonisolated struct SolidKey: EnvironmentKey { static let defaultValue = false }

extension EnvironmentValues {
    nonisolated var isSolid: Bool {
        get { self[SolidKey.self] }
        set { self[SolidKey.self] = newValue }
    }
}

/// Behind the whole window: the page colour, with a breath of the accent in the corner of the sidebar, so its glass has
/// something warm to show.
struct ColourField: View {
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        Palette.bg
            .overlay {
                RadialGradient(colors: [Palette.accent.opacity(scheme == .dark ? 0.16 : 0.13), Palette.accent.opacity(0)],
                               center: .topLeading, startRadius: 0, endRadius: 460)
            }
            .ignoresSafeArea()
            .accessibilityHidden(true)
    }
}
