import SwiftUI

/// A short result ("Saved"), above everything for a moment.
struct ToastView: View {
    @Binding var flash: AppModel.Flash?
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        ZStack {
            if let flash {
                Text(flash.text)
                    .font(.body(13, .medium)).multilineTextAlignment(.center)
                    .foregroundStyle(flash.isProblem ? .white : Palette.bg)
                    .padding(.horizontal, 16).padding(.vertical, 8)
                    .background(flash.isProblem ? Palette.danger : Palette.ink, in: .rect(cornerRadius: 18, style: .continuous))
                    .shadow(color: Palette.shadow.opacity(0.28), radius: 18, y: 10)
                    .padding(.horizontal, 20)
                    .transition(.offset(y: reduceMotion ? 0 : 16).combined(with: .opacity))
                    .task(id: flash.id) {
                        try? await Task.sleep(for: .seconds(flash.isProblem ? 5 : 2))
                        if self.flash?.id == flash.id { self.flash = nil }
                    }
            }
        }
        .animation(.spring(duration: 0.3, bounce: 0.2), value: flash)
        .allowsHitTesting(false)
    }
}
