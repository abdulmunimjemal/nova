"""The user's own app and site skills reach the model only for the app or site they name."""
from novakit.hands import app_tips


def test_skills_match_by_app_and_site(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVA_DATA_DIR", str(tmp_path))
    assert app_tips.skills() == []
    for name, meta, body in (("a", "apps: [my app]", "Press n."), ("s", "sites: [example.com/app]", "Press r.")):
        (tmp_path / "skills" / name).mkdir(parents=True)
        (tmp_path / "skills" / name / "SKILL.md").write_text(f"---\nname: {name}\ndescription: d\nmetadata:\n  {meta}\n---\n{body}\n")
    assert "Press n" in app_tips.tip_for("My App") and app_tips.tip_for("Other") is None
    assert "Press r" in app_tips.site_tip_for("Browser: https://example.com/app Home")[1]
    assert app_tips.site_tip_for("https://example.org") is None
