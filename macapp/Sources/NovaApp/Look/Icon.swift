import SwiftUI

/// Nova's icons: SF Symbols that stand for the same things as the line icons of the old window, all in one weight.
enum Icon: String {
    case thread = "bubble.left", today = "sun.max", tasks = "checkmark.circle", meetings = "person.2"
    case memory = "bookmark", skills = "sparkles", rules = "slider.horizontal.3", history = "clock.arrow.circlepath"
    case settings = "gearshape"
    case search = "magnifyingglass", screen = "display", mic = "microphone", micOff = "microphone.slash", close = "xmark"
    case plus, check = "checkmark", warn = "exclamationmark.triangle.fill", down = "arrow.down.circle"
    case back = "chevron.left", stop = "stop.fill"
}

/// An icon in the current colour, as large as the line of text beside it wants. Pictures only: what they stand for is
/// said by their button or row.
struct IconView: View {
    let icon: Icon
    var size: CGFloat = 17

    init(_ icon: Icon, size: CGFloat = 17) { (self.icon, self.size) = (icon, size) }

    var body: some View {
        Image(systemName: icon.rawValue)
            .font(.system(size: size * (icon == .meetings ? 0.7 : 0.82), weight: .medium))
            .frame(width: size, height: size)
            .accessibilityHidden(true)
    }
}
