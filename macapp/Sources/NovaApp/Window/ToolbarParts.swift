import SwiftUI

/// A search in the toolbar: glass with Nova's purple in it, ending where the page's column ends.
private struct ToolbarSearch: View {
    let prompt: String
    @Binding var text: String
    /// True asks for the keyboard; it may be set before this field is on screen.
    @Binding var wantsKeyboard: Bool
    let room: CGFloat
    let submit: () -> Void
    @FocusState private var isFocused: Bool

    var body: some View {
        HStack(spacing: 7) {
            IconView(.search, size: 15).foregroundStyle(Palette.ink2)
            TextField(prompt, text: $text, prompt: Text(prompt).foregroundStyle(Palette.ink2))
                .textFieldStyle(.plain).font(.body(13)).foregroundStyle(Palette.ink).focused($isFocused)
                .onSubmit(submit)
                .onExitCommand { if text.isEmpty { isFocused = false } else { text = "" } }
                .accessibilityAddTraits(.isSearchField)
            if !text.isEmpty { IconButton("Clear", .close, size: 20) { text = "" } }
        }
        .padding(.leading, 12).padding(.trailing, 8)
        .frame(width: room, height: 34)
        .novaGlass(.capsule, isInteractive: true)
        .overlay { Capsule().strokeBorder(Palette.accent, lineWidth: isFocused ? 1.5 : 0).allowsHitTesting(false) }
        .background(KeyboardTaker(wants: $wantsKeyboard))
    }
}

/// Gives the keyboard to the text field beside it. A field in a toolbar does not take focus from SwiftUI's FocusState,
/// so this asks the window.
private struct KeyboardTaker: NSViewRepresentable {
    @Binding var wants: Bool

    func makeNSView(context: Context) -> Finder { Finder() }

    func updateNSView(_ view: Finder, context: Context) {
        view.done = { wants = false }
        view.wants = wants
    }

    final class Finder: NSView {
        var done: () -> Void = {}
        var wants = false { didSet { if wants, !oldValue { take() } } }

        /// The field may be asked for before it is on screen.
        override func viewDidMoveToWindow() { if wants { take() } }

        /// A toolbar that is changing pages drops the focus again, so it counts only when it has stayed.
        private func take(tries: Int = 12) {
            DispatchQueue.main.async { [weak self] in
                guard let self, wants, tries > 0 else { return }
                if let window, let field = field(), field.currentEditor() == nil { window.makeFirstResponder(field) }
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.08) { [weak self] in
                    guard let self, wants else { return }
                    if window != nil, field()?.currentEditor() != nil { wants = false; done() } else { take(tries: tries - 1) }
                }
            }
        }

        /// The nearest field that can be typed in: in this view's parent, then in the parent's parent.
        private func field() -> NSTextField? {
            var near = superview
            for _ in 0..<8 {
                guard let here = near else { return nil }
                if let found = Self.editable(in: here) { return found }
                near = here.superview
            }
            return nil
        }

        private static func editable(in view: NSView) -> NSTextField? {
            if let field = view as? NSTextField, field.isEditable { return field }
            return view.subviews.lazy.compactMap(editable).first
        }
    }
}

/// A button in the toolbar, of the same glass.
struct ToolbarKey: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(.body(13, .medium)).foregroundStyle(Palette.ink).labelStyle(.titleAndIcon)
            .padding(.horizontal, 14).frame(height: 34).contentShape(.capsule)
            .novaGlass(.capsule, isInteractive: true)
            .opacity(configuration.isPressed ? 0.7 : 1)
    }
}

private struct ToolbarSpot<Item: View>: ViewModifier {
    let isAtEdge: Bool
    let item: Item
    @Environment(Router.self) private var router

    func body(content: Content) -> some View {
        content.toolbar {
            ToolbarItem(placement: .primaryAction) { item.padding(.trailing, isAtEdge ? 8 : router.inset - 4) }
                .sharedBackgroundVisibility(.hidden)
        }
    }
}

private struct Searched: ViewModifier {
    let prompt: String
    @Binding var text: String
    @Binding var wantsKeyboard: Bool
    let submit: () -> Void
    @Environment(Router.self) private var router

    func body(content: Content) -> some View {
        let room = min(340, max(180, router.pageWidth - 2 * router.inset - 130))
        content.atToolbarEnd { ToolbarSearch(prompt: prompt, text: $text, wantsKeyboard: $wantsKeyboard, room: room, submit: submit) }
    }
}

extension View {
    /// Puts something at the right end of the toolbar, over the right edge of the page's column, or of the window when
    /// the page fills it.
    func atToolbarEnd(isAtEdge: Bool = false, @ViewBuilder _ item: () -> some View) -> some View {
        modifier(ToolbarSpot(isAtEdge: isAtEdge, item: item()))
    }

    func search(_ text: Binding<String>, _ prompt: String, wantsKeyboard: Binding<Bool> = .constant(false), submit: @escaping () -> Void = {}) -> some View {
        modifier(Searched(prompt: prompt, text: text, wantsKeyboard: wantsKeyboard, submit: submit))
    }
}
