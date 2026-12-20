import SwiftUI

struct SkillsPage: View {
    let model: AppModel
    let router: Router

    var body: some View {
        Loading(model: model, areas: ["skills"]) { api in
            try await api.get("skills") as SkillsReply
        } content: { SkillShelf(model: model, router: router, skills: $0.skills) }
    }
}

private struct SkillShelf: View {
    let model: AppModel
    let router: Router
    let skills: [Skill]
    @ViewState private var chosen: String?

    var body: some View {
        PageScroll(page: .skills) { _ in
            PageHead(title: "Skills", about: "Things Nova has learned to do. After a task worth repeating, Nova writes down "
                     + "the steps so it does them better next time.")
            if skills.isEmpty {
                EmptyPage("No skills yet. When Nova finishes a task worth repeating, it writes down the steps here.")
            } else if isWide {
                let skill = skills.first { $0.name == chosen } ?? skills[0]
                HStack(alignment: .top, spacing: 22) {
                    list(selected: skill.name) { chosen = $0.name }.frame(width: min(380, max(280, router.pageWidth * 0.28)))
                    SkillReader(model: model, skill: skill).id(skill.name)
                        .padding(EdgeInsets(top: 26, leading: 32, bottom: 30, trailing: 32))
                        .frame(maxWidth: .infinity, minHeight: 280, alignment: .topLeading)
                        .card()
                }
            } else {
                list(selected: nil, open: show)
            }
        }
        .onAppear {
            chosen = router.takeDetail()
            if let skill = skills.first(where: { $0.name == chosen }), !isWide { show(skill) }
        }
    }

    /// Room for the list and the steps side by side; below it a skill opens over the list.
    private var isWide: Bool { router.pageWidth >= 980 }

    private func show(_ skill: Skill) {
        router.sheet = SidePanel(skill.title) {
            ScrollView { SkillReader(model: model, skill: skill).padding(EdgeInsets(top: 16, leading: 24, bottom: 30, trailing: 24)) }
        }
    }

    private func list(selected: String?, open: @escaping (Skill) -> Void) -> some View {
        VStack(spacing: 8) {
            ForEach(skills) { skill in
                Button { open(skill) } label: {
                    VStack(alignment: .leading, spacing: 4) {
                        HStack(spacing: 8) {
                            IconView(.skills, size: 15).foregroundStyle(Palette.accent)
                            Text(skill.title).font(.round(14))
                        }
                        Text(skill.description).font(.body(13)).lineSpacing(2).foregroundStyle(Palette.ink2)
                            .multilineTextAlignment(.leading)
                        Text("Used \(skill.times)\(skill.updated.map { ", updated \(Say.ago($0))" } ?? "")")
                            .font(.body(11.5)).foregroundStyle(Palette.ink3).padding(.top, 2)
                    }
                    .padding(.horizontal, 14).padding(.vertical, 12)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .card(radius: 12, ring: skill.name == selected ? Palette.accent : nil)
                    .contentShape(.rect)
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(skill.name == selected ? .isSelected : [])
            }
        }
    }
}

private struct SkillReader: View {
    let model: AppModel
    let skill: Skill
    @ViewState private var text: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 12) {
                Text("Used \(skill.times)")
                if let updated = skill.updated { Text("Updated \(Say.ago(updated))") }
                Text(skill.name)
            }
            .font(.body(12)).foregroundStyle(Palette.ink3)
            Text(skill.title).font(.round(21, .bold)).accessibilityAddTraits(.isHeader)
            if let text { ProseView(blocks: steps(text), size: 14) }
        }
        .task(id: model.revision(of: ["skills"])) {
            let reply: SkillReply? = try? await model.api.get("skills/\(skill.name)")
            text = reply?.text ?? text
        }
    }

    /// The file's own title says what stands above it already.
    private func steps(_ text: String) -> [Prose.Block] {
        let blocks = Prose.markdown(text)
        if case .heading(let title)? = blocks.first, title.localizedCaseInsensitiveCompare(skill.title) == .orderedSame {
            return Array(blocks.dropFirst())
        }
        return blocks
    }
}
