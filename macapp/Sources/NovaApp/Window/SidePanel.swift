import SwiftUI

/// Something opened from a page, in a panel that slides in from the right over the window.
struct SidePanel: Identifiable {
    let id = UUID()
    var title: String
    var detail = ""
    let content: AnyView

    init(_ title: String, detail: String = "", @ViewBuilder content: () -> some View) {
        (self.title, self.detail, self.content) = (title, detail, AnyView(content()))
    }
}

struct SidePanelView: View {
    let panel: SidePanel
    let close: () -> Void

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 10) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(panel.title).font(.round(16)).accessibilityAddTraits(.isHeader)
                    if !panel.detail.isEmpty { Text(panel.detail).font(.body(12)).foregroundStyle(Palette.ink3) }
                }
                Spacer()
                IconButton("Close", .close, action: close)
            }
            .padding(EdgeInsets(top: 14, leading: 22, bottom: 10, trailing: 14))
            .overlay(alignment: .bottom) { Hairline() }
            panel.content.frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        }
        .frame(maxWidth: 560)
        .background(Palette.surface, in: .rect(cornerRadius: 14, style: .continuous))
        .clipShape(.rect(cornerRadius: 14, style: .continuous))
        .shadow(color: Palette.shadow.opacity(0.3), radius: 30, y: 12)
        .padding(12)
        .onExitCommand(perform: close)
        .accessibilityElement(children: .contain)
        .accessibilityAddTraits(.isModal)
    }
}
