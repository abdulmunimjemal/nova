import SwiftUI

/// The small mascot of the window's sidebar: the drawing in novakit/ui/web/index.html, with its few motions.
/// The floating one is drawn with layers in Panel/MascotPage.swift.
struct Mascot: View {
    var mood: Mood = .listening
    /// Grey: not running, or listening is paused.
    var isOff = false
    var size: CGFloat = 40
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @ViewState private var isBlinking = false
    @ViewState private var isTalking = false
    @ViewState private var turn = 0.0

    private var look: MascotLook { MascotLooks.shared.look }
    private var isAsleep: Bool { !isOff && mood == .sleeping }
    private var isThinking: Bool { mood == .thinking || mood == .acting }
    private var isAwake: Bool { !isOff && mood.isLive }

    var body: some View {
        ZStack {
            Drawn("M32 20C32 15 33.5 11.5 35.5 8.6", box: 64)
                .stroke(Color(look.recolour(RGB(0x8a77f2))), style: line(1.8))
            Circle()
                .fill(RadialGradient(colors: [Self.glow, Self.sun.opacity(0)], center: .center, startRadius: 0, endRadius: 6 * k))
                .frame(width: 12 * k, height: 12 * k)
                .opacity(look.tip == .bare ? 0 : isAwake ? 1 : 0.35)
                .position(x: 36 * k, y: 7.6 * k)
            Drawn(Self.tipShape(look.tip), box: 64)
                .fill(Self.starlight)
                .rotationEffect(.degrees(look.tip == .star ? turn : 0), anchor: Self.tip)
                .scaleEffect(isAwake ? 1.25 : 1, anchor: Self.tip)
            Drawn("M32 19C46 19 52 30 52 40C52 51 43.5 57 32 57C20.5 57 12 51 12 40C12 30 18 19 32 19Z", box: 64)
                .fill(EllipticalGradient(stops: Self.body(look), center: UnitPoint(x: 0.4125, y: 0.4625), endRadiusFraction: 0.5))
            Ellipse().fill(.white.opacity(0.55)).frame(width: 10 * k, height: 5.6 * k)
                .rotationEffect(.degrees(-24)).position(x: 24.5 * k, y: 27 * k)
            ForEach([25.6, 38.4], id: \.self) { x in
                Ellipse().fill(Color(look.recolour(Self.night))).frame(width: 5.2 * k, height: 6.8 * k)
                    .scaleEffect(y: isAsleep ? 0.18 : isBlinking ? 0.1 : 1)
                    .position(x: x * k, y: 40 * k)
            }
            ForEach(look.cheeks ? [20.5, 43.5] : [], id: \.self) { x in
                Ellipse().fill(Self.cheek).frame(width: 6 * k, height: 3.6 * k).position(x: x * k, y: 45.5 * k)
            }
            Drawn("M29.2 46.4Q32 48.6 34.8 46.4", box: 64)
                .stroke(Color(look.recolour(Self.night)), style: line(1.6))
                .scaleEffect(y: isTalking ? 1.6 : 1, anchor: UnitPoint(x: 0.5, y: 47 / 64))
        }
        .frame(width: size, height: size)
        .compositingGroup()
        .shadow(color: Color(look.recolour(RGB(0x6250de))).opacity(0.28), radius: 3 * k * 1.6, y: 3 * k * 1.6)
        .grayscale(isOff ? 1 : 0)
        .opacity(isOff ? 0.55 : 1)
        .animation(reduceMotion ? nil : .spring(duration: 0.4, bounce: 0.3), value: isAwake)
        .task(id: motion) { await move() }
        .accessibilityHidden(true)
    }

    /// Drawn on a 64 point grid.
    private var k: CGFloat { size / 64 }
    private func line(_ width: CGFloat) -> StrokeStyle { StrokeStyle(lineWidth: width * k, lineCap: .round) }

    private enum Motion { case none, blink, talk, spin }
    private var motion: Motion {
        if reduceMotion || isOff || isAsleep { return .none }
        return mood == .speaking ? .talk : isThinking ? .spin : .blink
    }

    private func move() async {
        (isBlinking, isTalking, turn) = (false, false, 0)
        switch motion {
        case .none: return
        case .talk: withAnimation(.easeInOut(duration: 0.36).repeatForever()) { isTalking = true }
        case .spin: withAnimation(.linear(duration: 1.6).repeatForever(autoreverses: false)) { turn = 360 }
        case .blink:
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(6.2))
                withAnimation(.easeInOut(duration: 0.13)) { isBlinking = true }
                try? await Task.sleep(for: .milliseconds(140))
                withAnimation(.easeInOut(duration: 0.16)) { isBlinking = false }
            }
        }
    }

    private static let tip = UnitPoint(x: 36 / 64, y: 7.4 / 64)
    static let night = RGB(0x1b1540)
    private static let glow = Color(red: 1, green: 0.953, blue: 0.69)
    private static let sun = Color(red: 1, green: 0.843, blue: 0.416)
    private static let starlight = Color(red: 1, green: 0.886, blue: 0.478)
    private static let cheek = Color(red: 1, green: 0.549, blue: 0.714).opacity(0.55)
    static func body(_ look: MascotLook) -> [Gradient.Stop] {
        [(0xfbf8ff, 0), (0xd4c8ff, 0.3), (0x9d8cfb, 0.64), (0x6a57e6, 1)].map {
            .init(color: Color(look.recolour(RGB($0.0))), location: $0.1)
        }
    }

    /// What the antenna carries, on the 64 point grid.
    private static func tipShape(_ tip: MascotLook.Tip) -> String {
        switch tip {
        case .star: "M36 4.2c.5 2.2.9 2.6 3.2 3.2-2.3.5-2.7.9-3.2 3.2-.5-2.3-.9-2.7-3.2-3.2 2.3-.6 2.7-1 3.2-3.2Z"
        case .heart: "M36 10.6C34.3 9.3 32.9 8.1 32.9 6.8C32.9 4.9 35.3 4.6 36 6.2C36.7 4.6 39.1 4.9 39.1 6.8C39.1 8.1 37.7 9.3 36 10.6Z"
        case .dot: "M36 5.2C39 5.2 39 9.6 36 9.6C33 9.6 33 5.2 36 5.2Z"
        case .bare: ""
        }
    }
}

/// The mascot's face beside Nova's words: the round one of the old thread.
struct NovaFace: View {
    var size: CGFloat = 24

    var body: some View {
        Circle()
            .fill(RadialGradient(stops: Mascot.body(MascotLooks.shared.look), center: UnitPoint(x: 0.36, y: 0.30), startRadius: 0, endRadius: size * 0.95))
            .overlay {
                HStack(spacing: size * 0.117) {
                    ForEach(0..<2, id: \.self) { _ in
                        Capsule().fill(Color(MascotLooks.shared.look.recolour(Mascot.night))).frame(width: size * 0.108, height: size * 0.15)
                    }
                }
                .offset(y: size * 0.033)
            }
            .frame(width: size, height: size)
            .shadow(color: Palette.accent.opacity(0.35), radius: 1.5, y: 1)
            .accessibilityHidden(true)
    }
}

/// Nova is thinking: the three dots that circle the mascot, in a row.
struct ThinkingDots: View {
    var size: CGFloat = 5
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        TimelineView(.animation(minimumInterval: 1 / 30, paused: reduceMotion)) { context in
            let time = context.date.timeIntervalSinceReferenceDate
            HStack(spacing: size * 0.7) {
                ForEach(0..<3, id: \.self) { index in
                    let wave = reduceMotion ? 0.5 : max(0, sin(time * 4.5 - Double(index) * 0.8))
                    Circle().fill(Palette.accent).frame(width: size, height: size)
                        .opacity(0.4 + 0.6 * wave).offset(y: -size * 0.5 * wave)
                }
            }
        }
        .accessibilityLabel("Thinking")
    }
}

private extension Color {
    init(_ rgb: RGB) { self.init(red: rgb.r, green: rgb.g, blue: rgb.b) }
}
