"""A release takes its notes from the changelog: the version in VERSION must have some."""
from scripts import release_notes


def test_the_notes_of_one_version():
    log = "# Changelog\n\n## 1.10.0 - today\n\n- ten\n\n## 1.1.0\n\n- one\n- more\n"
    assert release_notes.notes(log, "1.1.0") == "- one\n- more" and release_notes.notes(log, "1.10.0") == "- ten"
    assert release_notes.notes(log, "1.1") == release_notes.notes(log, "2.0.0") == ""


def test_this_version_has_notes():
    version = (release_notes.ROOT / "VERSION").read_text().strip()
    assert release_notes.notes((release_notes.ROOT / "CHANGELOG.md").read_text(), version)
