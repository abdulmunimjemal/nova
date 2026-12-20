import SwiftUI

// The controls of the old window, as native styles: they keep the keyboard, VoiceOver and the focus ring.

/// A push button: a white key with a hairline, the accent colour when it is the one to press, or only its words.
struct NovaButton: ButtonStyle {
    enum Kind { case plain, primary, quiet, danger }
    var kind = Kind.plain
    var isSmall = false

    func makeBody(configuration: Configuration) -> some View { Key(style: self, configuration: configuration) }

    private struct Key: View {
        let style: NovaButton
        let configuration: Configuration
        @Environment(\.isEnabled) private var isEnabled
        @ViewState private var isHovered = false

        var body: some View {
            let kind = style.kind, small = style.isSmall
            configuration.label
                .labelStyle(KeyLabel())
                .font(.body(small ? 12 : 13, .medium))
                .lineLimit(1)
                .fixedSize()
                .foregroundStyle(kind == .primary ? Palette.onAccent : kind == .quiet ? Palette.accentInk
                                 : kind == .danger ? Palette.danger : Palette.ink)
                .padding(.horizontal, kind == .quiet ? 8 : small ? 9 : 12)
                .padding(.vertical, small ? 3 : kind == .quiet ? 4 : 5.5)
                .background { face.compositingGroup() }
                .offset(y: configuration.isPressed ? 0.5 : 0)
                .opacity(isEnabled ? 1 : 0.5)
                .contentShape(.rect(cornerRadius: 8))
                .onHover { isHovered = $0 && isEnabled }
        }

        @ViewBuilder private var face: some View {
            let shape = RoundedRectangle(cornerRadius: style.isSmall ? 7 : 8, style: .continuous)
            switch style.kind {
            case .primary:
                shape.fill(Palette.accent).brightness(configuration.isPressed ? -0.05 : isHovered ? 0.04 : 0)
                    .shadow(color: Palette.shadow.opacity(0.10), radius: 1, y: 1)
            case .quiet: shape.fill(isHovered ? Palette.accentSoft : .clear)
            case .plain, .danger:
                shape.fill(isHovered ? Palette.fill : Palette.surface)
                    .strokeBorder(Palette.line2, lineWidth: 0.5)
                    .shadow(color: Palette.shadow.opacity(0.06), radius: 1, y: 1)
            }
        }
    }

    private struct KeyLabel: LabelStyle {
        func makeBody(configuration: Configuration) -> some View {
            HStack(spacing: 6) { configuration.icon; configuration.title }
        }
    }
}

extension ButtonStyle where Self == NovaButton {
    static var nova: NovaButton { NovaButton() }
    static func nova(_ kind: NovaButton.Kind, isSmall: Bool = false) -> NovaButton { NovaButton(kind: kind, isSmall: isSmall) }
}

/// Words that act, in the accent colour.
struct LinkButton: ButtonStyle {
    var size: CGFloat = 12

    func makeBody(configuration: Configuration) -> some View { Words(size: size, configuration: configuration) }

    private struct Words: View {
        let size: CGFloat
        let configuration: Configuration
        @ViewState private var isHovered = false

        var body: some View {
            configuration.label.font(.body(size, .medium)).foregroundStyle(Palette.accentInk).underline(isHovered)
                .opacity(configuration.isPressed ? 0.6 : 1).contentShape(.rect).onHover { isHovered = $0 }
        }
    }
}

/// A button that is only an icon.
struct IconButton: View {
    let title: String
    let icon: Icon
    var size: CGFloat = 28
    let action: () -> Void
    @ViewState private var isHovered = false

    init(_ title: String, _ icon: Icon, size: CGFloat = 28, action: @escaping () -> Void) {
        (self.title, self.icon, self.size, self.action) = (title, icon, size, action)
    }

    var body: some View {
        Button(action: action) {
            IconView(icon, size: size * 0.56)
                .foregroundStyle(isHovered ? Palette.ink : Palette.ink2)
                .frame(width: size, height: size)
                .background(isHovered ? Palette.fill : .clear, in: .rect(cornerRadius: 7))
                .contentShape(.rect)
        }
        .buttonStyle(.plain)
        .onHover { isHovered = $0 }
        .help(title)
        .accessibilityLabel(title)
    }
}

/// The old window's switch: 38 by 22, in the accent colour.
struct NovaSwitch: ToggleStyle {
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        HStack(spacing: 16) {
            configuration.label
            Button { configuration.isOn.toggle() } label: {
                Capsule().fill(configuration.isOn ? Palette.accent : Palette.fill2)
                    .frame(width: 38, height: 22)
                    .overlay(alignment: configuration.isOn ? .trailing : .leading) {
                        Circle().fill(.white).shadow(color: .black.opacity(0.25), radius: 1.5, y: 1).padding(2)
                    }
                    .animation(.spring(duration: 0.22, bounce: 0.25), value: configuration.isOn)
            }
            .buttonStyle(.plain)
        }
        .opacity(isEnabled ? 1 : 0.5)
        .accessibilityRepresentation { Toggle(isOn: configuration.$isOn) { configuration.label } }
    }
}

extension ToggleStyle where Self == NovaSwitch { static var nova: NovaSwitch { NovaSwitch() } }

/// The look of a field to write in, with the accent ring while it has the keyboard.
private struct FieldFace: ViewModifier {
    let isFocused: Bool
    var radius: CGFloat = 8
    var fill = Palette.surface

    func body(content: Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: radius, style: .continuous)
        content
            .background(isFocused ? Palette.surface : fill, in: shape)
            .overlay { shape.strokeBorder(isFocused ? Palette.accent : Palette.line2, lineWidth: isFocused ? 1 : 0.5) }
            .background { shape.inset(by: -3).fill(isFocused ? Palette.accentSoft2 : .clear) }
            .animation(.easeOut(duration: 0.14), value: isFocused)
    }
}

extension View {
    func fieldFace(isFocused: Bool, radius: CGFloat = 8, fill: Color = Palette.surface) -> some View {
        modifier(FieldFace(isFocused: isFocused, radius: radius, fill: fill))
    }

    /// A white card with the soft purple shadow.
    func card(radius: CGFloat = 14, ring: Color? = nil) -> some View { modifier(CardFace(radius: radius, ring: ring)) }
}

private struct CardFace: ViewModifier {
    let radius: CGFloat
    let ring: Color?
    @Environment(\.colorScheme) private var scheme

    func body(content: Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: radius, style: .continuous), isDark = scheme == .dark
        content.background {
            shape.fill(Palette.surface)
                .shadow(color: Palette.shadow.opacity(isDark ? 0.2 : 0.06), radius: 1, y: 1)
                .shadow(color: Palette.shadow.opacity(isDark ? 0.4 : 0.09), radius: 10, y: 8)
            if let ring { shape.strokeBorder(ring, lineWidth: 1) }
            else if isDark { shape.strokeBorder(.white.opacity(0.05), lineWidth: 0.5) }
        }
    }
}

/// A one-line field, sent with Return.
struct NovaField: View {
    let prompt: String
    @Binding var text: String
    var size: CGFloat = 13.5
    var radius: CGFloat = 8
    var padding = EdgeInsets(top: 6, leading: 10, bottom: 6, trailing: 10)
    var submit: () -> Void = {}
    @FocusState private var isFocused: Bool

    var body: some View {
        TextField(prompt, text: $text, prompt: Text(prompt).foregroundStyle(Palette.ink3))
            .textFieldStyle(.plain)
            .font(.body(size))
            .foregroundStyle(Palette.ink)
            .focused($isFocused)
            .padding(padding)
            .fieldFace(isFocused: isFocused, radius: radius)
            .contentShape(.rect)
            .onTapGesture { isFocused = true }
            .onSubmit(submit)
    }
}

/// A small fact in a pill: "From Nova", "Due today".
struct Chip: View {
    enum Kind { case plain, nova, soon, late, good }
    let text: String
    var kind = Kind.plain

    init(_ text: String, _ kind: Kind = .plain) { (self.text, self.kind) = (text, kind) }

    var body: some View {
        let (fill, ink) = switch kind {
        case .plain: (Palette.fill, Palette.ink2)
        case .nova: (Palette.accentSoft, Palette.accentInk)
        case .soon: (Palette.starSoft, Palette.starInk)
        case .late: (Palette.dangerSoft, Palette.danger)
        case .good: (Palette.okSoft, Palette.ok)
        }
        Text(text).font(.body(11.5, .medium)).foregroundStyle(ink).lineLimit(1)
            .padding(.horizontal, 7).padding(.vertical, 2).background(fill, in: .capsule)
    }
}

/// A coloured dot in front of a title.
struct Dot: View {
    let colour: Color
    var size: CGFloat = 7
    var body: some View { Circle().fill(colour).frame(width: size, height: size).accessibilityHidden(true) }
}

/// The hairline between rows.
struct Hairline: View {
    var body: some View { Rectangle().fill(Palette.line).frame(height: 0.5).accessibilityHidden(true) }
}

/// Pick one of a few, from a menu.
struct Choice<Value: Hashable>: View {
    let label: String
    let options: [(Value, String)]
    let value: Value
    let pick: (Value) -> Void

    var body: some View {
        Menu {
            Picker(label, selection: Binding(get: { value }, set: { pick($0) })) {
                ForEach(options, id: \.0) { Text($0.1).tag($0.0) }
            }
            .pickerStyle(.inline).labelsHidden()
        } label: {
            HStack(spacing: 8) {
                Text(options.first { $0.0 == value }?.1 ?? "").font(.body(13)).lineLimit(1)
                Image(systemName: "chevron.up.chevron.down").font(.system(size: 8.5, weight: .semibold))
                    .foregroundStyle(Palette.ink3)
            }
            .foregroundStyle(Palette.ink2)
            .padding(.leading, 10).padding(.trailing, 8).frame(height: 27)
            .fieldFace(isFocused: false)
            .contentShape(.rect)
        }
        .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden)
        .fixedSize()
        .accessibilityLabel(label)
        .accessibilityValue(options.first { $0.0 == value }?.1 ?? "")
    }
}

// MARK: Rows in a group, for settings and lists

/// Rows on one white surface, with a hairline between them.
struct RowGroup<Content: View>: View {
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Group(subviews: content) { rows in
                ForEach(rows) { row in
                    row
                    if row.id != rows.last?.id { Hairline().padding(.leading, 16) }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .clipShape(.rect(cornerRadius: 12, style: .continuous))
        .card(radius: 12)
    }
}

/// A group with its title above it and a remark below.
struct TitledGroup<Content: View>: View {
    let title: String
    var remark = ""
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title).font(.round(13)).foregroundStyle(Palette.ink2).padding(.leading, 4)
                .accessibilityAddTraits(.isHeader)
            RowGroup { content }
            if !remark.isEmpty { Remark(remark) }
        }
    }
}

struct Remark: View {
    let text: String
    init(_ text: String) { self.text = text }
    var body: some View { Text(text).font(.body(12.5)).foregroundStyle(Palette.ink3).padding(.horizontal, 4) }
}

/// What a row is about: its name, and a line that explains it.
struct RowLabel: View {
    let title: String
    var help = ""
    var dot: Color?

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 8) {
                if let dot { Dot(colour: dot) }
                Text(title).font(.body(13.5, .medium)).foregroundStyle(Palette.ink)
            }
            if !help.isEmpty {
                Text(help).font(.body(12)).lineSpacing(1.5).foregroundStyle(Palette.ink3)
                    .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// A row: what it is about at the left, its control at the right.
struct Row<Control: View>: View {
    let title: String
    var help = ""
    var dot: Color?
    @ViewBuilder let control: Control

    var body: some View {
        HStack(spacing: 16) {
            RowLabel(title: title, help: help, dot: dot)
            HStack(spacing: 8) { control }.font(.body(13)).foregroundStyle(Palette.ink2).layoutPriority(1)
        }
        .modifier(RowSpace())
    }
}

struct RowSpace: ViewModifier {
    func body(content: Content) -> some View {
        content.padding(.horizontal, 16).padding(.vertical, 10)
            .frame(maxWidth: .infinity, minHeight: 46, alignment: .leading)
    }
}
