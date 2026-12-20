"""App and site skills reach the model only for the app or site they name; Nova itself ships with none."""
from novakit.hands import app_tips


def _skill(root, name, meta, body):
    (root / "skills" / name).mkdir(parents=True)
    (root / "skills" / name / "SKILL.md").write_text(f"---\nname: {name}\ndescription: d\nmetadata:\n{meta}\n---\n{body}\n")


def test_nothing_is_built_in(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVA_DATA_DIR", str(tmp_path))
    assert app_tips.skills() == [] and app_tips.actions_for("Any App", "https://example.com") == []


def test_the_users_own_skills_match_by_app_and_site(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVA_DATA_DIR", str(tmp_path))
    _skill(tmp_path, "my-app", "  apps: [my app]", "Press n for a new one.")
    _skill(tmp_path, "my-site", "  sites: [example.com/app]", "Press r for a box.")
    assert "Press n" in app_tips.tip_for("My App") and app_tips.tip_for("Other") is None
    site, tip = app_tips.site_tip_for("Browser: https://example.com/app Home")
    assert site == "example.com/app" and "Press r" in tip
    assert app_tips.site_tip_for("https://example.org") is None
