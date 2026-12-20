import AppKit
import SwiftUI

/// Nova's colours, the same values as the top of novakit/ui/web/style.css. With Increase Contrast on, the quiet
/// greys and the lines step up one shade.
nonisolated enum Palette {
    static let bg = colour(0xf8f7fc, 0x1b1a24)
    static let side = colour(0xefecf9, 0x24222f)
    static let surface = colour(0xffffff, 0x242230)
    static let fill = colour(0xf2f0f9, 0x2a2837)
    static let fill2 = colour(0xe9e6f5, 0x33303f)
    static let ink = colour(0x1d1b2b, 0xeeecf6)
    static let ink2 = colour(0x57536c, 0xaba6c0, strong: (0x3c3950, 0xd2cee2))
    static let ink3 = colour(0x8c88a2, 0x7a7591, strong: (0x57536c, 0xb6b1ca))
    static let line = colour(0x1d1b2b, 0xffffff, opacity: (0.085, 0.075), strong: 0.35)
    static let line2 = colour(0x1d1b2b, 0xffffff, opacity: (0.14, 0.13), strong: 0.5)
    static let accent = colour(0x6250de, 0xa395ff)
    /// Accent for words.
    static let accentInk = colour(0x4c3bc4, 0xb8adff)
    static let accentSoft = colour(0x6250de, 0xa395ff, opacity: (0.09, 0.12))
    static let accentSoft2 = colour(0x6250de, 0xa395ff, opacity: (0.16, 0.2))
    /// Words on the accent colour.
    static let onAccent = colour(0xffffff, 0x17142b)
    /// The user's own bubble.
    static let you = colour(0xece8fd, 0x35304f)
    static let star = colour(0xe9a628, 0xffcf5c)
    static let starSoft = colour(0xe9a628, 0xffcf5c, opacity: (0.14, 0.13))
    /// Star for words.
    static let starInk = colour(0xac7c29, 0xfad88a)
    static let onStar = colour(0x2b1d00, 0x2b1d00)
    static let danger = colour(0xd23d66, 0xff7c9b)
    static let dangerSoft = colour(0xd23d66, 0xff7c9b, opacity: (0.09, 0.11))
    static let ok = colour(0x2f9e6a, 0x5fd39c)
    static let okSoft = colour(0x2f9e6a, 0x5fd39c, opacity: (0.14, 0.14))
    /// The tint of Nova's glass.
    static let glass = colour(0xf1edff, 0x2a2542)
    static let hover = colour(0x7f78a0, 0x7f78a0, opacity: (0.10, 0.10))
    static let badge = colour(0x7f78a0, 0x7f78a0, opacity: (0.16, 0.16))
    static let sky = colour(0x3b9bd9, 0x3b9bd9)
    static let sun = colour(0xffd76a, 0xffd76a)
    static let shadow = colour(0x281e5a, 0x000000)

    private static func colour(_ light: Int, _ dark: Int, strong: (Int, Int)? = nil) -> Color {
        dynamic { isDark, isStrong in
            let (l, d) = isStrong ? strong ?? (light, dark) : (light, dark)
            return (isDark ? d : l, 1)
        }
    }

    private static func colour(_ light: Int, _ dark: Int, opacity: (Double, Double), strong: Double? = nil) -> Color {
        dynamic { isDark, isStrong in
            (isDark ? dark : light, isStrong ? strong ?? (isDark ? opacity.1 : opacity.0) : isDark ? opacity.1 : opacity.0)
        }
    }

    private static func dynamic(_ pick: @escaping @Sendable (Bool, Bool) -> (Int, Double)) -> Color {
        Color(nsColor: NSColor(name: nil) { appearance in
            let name = appearance.bestMatch(from: [.aqua, .darkAqua, .accessibilityHighContrastAqua,
                                                   .accessibilityHighContrastDarkAqua]) ?? .aqua
            let (hex, opacity) = pick(name == .darkAqua || name == .accessibilityHighContrastDarkAqua,
                                      name == .accessibilityHighContrastAqua || name == .accessibilityHighContrastDarkAqua)
            return NSColor(srgbRed: Double(hex >> 16) / 255, green: Double(hex >> 8 & 0xff) / 255,
                           blue: Double(hex & 0xff) / 255, alpha: opacity)
        })
    }
}

extension Font {
    /// Titles and badges: SF Pro Rounded.
    static func round(_ size: CGFloat, _ weight: Font.Weight = .semibold) -> Font {
        .system(size: size, weight: weight, design: .rounded)
    }
    static func body(_ size: CGFloat, _ weight: Font.Weight = .regular) -> Font { .system(size: size, weight: weight) }
    static func mono(_ size: CGFloat, _ weight: Font.Weight = .medium) -> Font { .system(size: size, weight: weight, design: .monospaced) }
}
