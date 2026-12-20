import SwiftUI

struct RootView: View {
    let model: AppModel
    @Bindable var router: Router
    let openSetup: () -> Void
    let showMeeting: () -> Void
    let setTitle: (String) -> Void
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @ViewState private var toolbarHeight: CGFloat = 52

    var body: some View {
        NavigationSplitView {
            Sidebar(model: model, router: router)
                .navigationSplitViewColumnWidth(min: 208, ideal: 236, max: 300)
        } detail: {
            page
                .scrollContentBackground(.hidden)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .mask { ToolbarFade(height: toolbarHeight) }
                .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { router.pageWidth = $0 }
                .onGeometryChange(for: CGFloat.self) { $0.safeAreaInsets.top } action: { toolbarHeight = $0 }
                .toolbar(removing: .title)
                .toolbar {
                    ToolbarItem(placement: .navigation) { ToolbarTitle(router: router) }.sharedBackgroundVisibility(.hidden)
                    ToolbarSpacer(.flexible)
                }
        }
        .background { ColourField() }
        .containerBackground(Palette.bg, for: .window)
        .overlay { sheet }
        .overlay(alignment: .bottom) {
            ToastView(flash: Binding(get: { model.flash }, set: { model.flash = $0 })).padding(.bottom, 24)
        }
        .font(.body(13.5))
        .foregroundStyle(Palette.ink)
        .tint(Palette.accent)
        .environment(router)
        .onChange(of: router.page) { router.sheet = nil }
        .onChange(of: router.title, initial: true) { setTitle(router.title) }
    }

    @ViewBuilder private var page: some View {
        switch router.page {
        case .thread: ThreadPage(model: model, router: router)
        case .today: TodayPage(model: model, router: router)
        case .tasks: TasksPage(model: model, router: router)
        case .meetings: MeetingsPage(model: model, router: router, showPanel: showMeeting)
        case .memory: MemoryPage(model: model)
        case .skills: SkillsPage(model: model, router: router)
        case .rules: RulesPage(model: model)
        case .history: HistoryPage(model: model, router: router)
        case .settings: SettingsPage(model: model, router: router, openSetup: openSetup)
        }
    }

    private var sheet: some View {
        ZStack(alignment: .trailing) {
            if let panel = router.sheet {
                Color(red: 0.08, green: 0.06, blue: 0.16).opacity(0.18)
                    .contentShape(.rect).onTapGesture { router.sheet = nil }
                    .accessibilityHidden(true).transition(.opacity)
                SidePanelView(panel: panel) { router.sheet = nil }
                    .transition(.offset(x: reduceMotion ? 0 : 24).combined(with: .opacity))
            }
        }
        .ignoresSafeArea()
        .animation(.smooth(duration: 0.22), value: router.sheet?.id)
    }
}

/// What scrolls under the toolbar fades away before it reaches the title and the search.
private struct ToolbarFade: View {
    let height: CGFloat

    var body: some View {
        VStack(spacing: 0) {
            LinearGradient(stops: [.init(color: .clear, location: 0.78), .init(color: .black, location: 1)],
                           startPoint: .top, endPoint: .bottom).frame(height: height + 12)
            Color.black
        }
        .ignoresSafeArea()
    }
}

/// The thread has no title of its own in the page, so it stands in the toolbar over its column, as it always did. Kept
/// on every page, empty, so the toolbar is always the same height.
private struct ToolbarTitle: View {
    let router: Router

    var body: some View {
        Text(router.page == .thread ? Page.thread.title : " ").font(.round(21, .bold)).foregroundStyle(Palette.ink)
            .padding(.leading, max(8, router.inset - 4)).fixedSize().accessibilityHidden(router.page != .thread)
    }
}

/// The mascot and what Nova does, the pages, and the one switch people reach for.
private struct Sidebar: View {
    let model: AppModel
    let router: Router
    @Namespace private var selection
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            who
            VStack(spacing: 2) {
                ForEach(Page.allCases) { page in
                    NavRow(page: page, isOn: router.page == page, badge: badge(page), selection: selection) { router.page = page }
                }
            }
            .animation(reduceMotion ? nil : .spring(duration: 0.28, bounce: 0.12), value: router.page)
            .focusable()
            .focusEffectDisabled()
            .onMoveCommand(perform: move)
            .accessibilityElement(children: .contain)
            .accessibilityLabel("Sections")
            Spacer(minLength: 12)
            footer
        }
        .padding(EdgeInsets(top: 4, leading: 10, bottom: 12, trailing: 10))
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background { Palette.side.opacity(0.72).ignoresSafeArea() }
    }

    private func move(_ direction: MoveCommandDirection) {
        let pages = Page.allCases
        guard let at = pages.firstIndex(of: router.page) else { return }
        if direction == .down, at < pages.count - 1 { router.page = pages[at + 1] }
        if direction == .up, at > 0 { router.page = pages[at - 1] }
    }

    private var isOff: Bool { !model.isOnline || model.listening == .paused }

    private var who: some View {
        HStack(spacing: 11) {
            Mascot(mood: model.moment.mood, isOff: isOff)
            VStack(alignment: .leading, spacing: 1) {
                Text("Nova").font(.round(16)).kerning(0.1)
                Text(model.stateText).font(.body(12)).lineLimit(1)
                    .foregroundStyle(!isOff && model.moment.mood.isLive ? Palette.accentInk : Palette.ink2)
                    .contentTransition(.opacity)
                    .animation(.smooth(duration: 0.2), value: model.stateText)
            }
        }
        .padding(EdgeInsets(top: 0, leading: 8, bottom: 18, trailing: 8))
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Nova")
        .accessibilityValue(model.stateText)
    }

    private func badge(_ page: Page) -> (count: Int, words: String) {
        switch page {
        case .today: (model.unread, model.unread == 1 ? "1 unread notice" : "\(model.unread) unread notices")
        case .tasks: (model.waiting, model.waiting == 1 ? "1 task waiting on you" : "\(model.waiting) tasks waiting on you")
        default: (0, "")
        }
    }

    private var footer: some View {
        VStack(spacing: 8) {
            if model.isOnline {
                let isPaused = model.listening == .paused
                Button { model.togglePause() } label: {
                    HStack(spacing: 7) {
                        IconView(isPaused ? .micOff : .mic, size: 15).contentTransition(.symbolEffect(.replace))
                        Text(isPaused ? "Resume listening" : "Pause listening").font(.body(12.5, .medium))
                    }
                    .frame(maxWidth: .infinity)
                }
                .buttonStyle(SidebarButton())
            }
            if model.isSample { Text("Showing sample data").font(.body(11.5)).foregroundStyle(Palette.ink3) }
        }
        .padding(.horizontal, 2)
    }
}

/// A key on the sidebar's glass: only a light fill, never a second layer of glass.
private struct SidebarButton: ButtonStyle {
    @Environment(\.colorScheme) private var scheme

    func makeBody(configuration: Configuration) -> some View {
        configuration.label.foregroundStyle(Palette.ink2).frame(height: 32)
            .background(.white.opacity((scheme == .dark ? 0.07 : 0.5) + (configuration.isPressed ? 0.12 : 0)), in: .capsule)
            .contentShape(.capsule)
    }
}

private struct NavRow: View {
    let page: Page
    let isOn: Bool
    let badge: (count: Int, words: String)
    let selection: Namespace.ID
    let open: () -> Void
    @ViewState private var isHovered = false

    var body: some View {
        Button(action: open) {
            HStack(spacing: 9) {
                IconView(page.icon).foregroundStyle(Palette.accent)
                Text(page.title).font(.body(13.5, isOn ? .semibold : .regular)).lineLimit(1)
                Spacer(minLength: 0)
                if badge.count > 0 { count }
            }
            .padding(.horizontal, 9).frame(height: 32)
            .background {
                let shape = RoundedRectangle(cornerRadius: 9, style: .continuous)
                if isOn { shape.fill(Palette.accentSoft2).matchedGeometryEffect(id: "selection", in: selection) }
                else if isHovered { shape.fill(Palette.hover) }
            }
            .contentShape(.rect)
        }
        .buttonStyle(.plain)
        .onHover { isHovered = $0 }
        .accessibilityLabel(page.title)
        .accessibilityValue(badge.count > 0 ? badge.words : "")
        .accessibilityAddTraits(isOn ? .isSelected : [])
    }

    private var count: some View {
        let isStar = page == .today
        return Text("\(badge.count)").font(.round(11)).monospacedDigit()
            .foregroundStyle(isStar ? Palette.onStar : Palette.ink2)
            .padding(.horizontal, 5).frame(minWidth: 18, minHeight: 18)
            .background(isStar ? Palette.star : Palette.badge, in: .capsule)
            .help(badge.words)
    }
}
