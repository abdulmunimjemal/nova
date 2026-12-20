"""Menu bar box placement, the settings panel schema and the first-run flow (novakit/ui/panels.py). Pure logic."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from novakit import settings  # noqa: E402
from novakit.ui import panels  # noqa: E402

SCREEN = (0, 0, 1512, 982)


def test_notch_from_auxiliary_areas():
    assert panels.notch((0, 950, 660, 32), (852, 950, 660, 32)) == (660, 950, 192, 32)
    assert panels.notch(None, None) is None
    assert panels.notch((0, 950, 0, 0), (852, 950, 660, 32)) is None


def test_presentation_popover_or_floating():
    notch = (660, 950, 192, 32)
    clear = (1200, 952, 24, 24)
    behind = (700, 952, 24, 24)
    assert panels.presentation(clear, True, SCREEN, notch) == "popover"
    assert panels.presentation(behind, True, SCREEN, notch) == "floating"     # hidden by the camera notch
    assert panels.presentation(clear, False, SCREEN, notch) == "floating"     # icon not drawn
    assert panels.presentation(None, True, SCREEN, notch) == "floating"
    assert panels.presentation((3000, 952, 24, 24), True, SCREEN, None) == "floating"   # off its screen


def test_floating_origin_centred_under_menu_bar():
    x, y = panels.floating_origin((360, 560), (0, 0, 1512, 950))
    assert x == 576 and y == 950 - 560 - 12


def test_prefs_schema_shows_what_has_a_plain_name():
    values = settings.DEFAULTS
    view = panels.prefs_schema(settings, values)
    keys = [i["key"] for g in view["groups"] for i in g["items"]]
    assert set(keys) == set(panels.LABELS) <= set(panels._flatten(settings.DEFAULTS))      # no name left over, none missing
    by = {i["key"]: i for g in view["groups"] for i in g["items"]}
    assert by["safety.level"]["kind"] == "select" and "careful" in by["safety.level"]["choices"]
    assert by["history.enabled"]["kind"] == "switch"
    assert all(g["title"] for g in view["groups"])


def test_probe_choices_reads_validation_messages():
    assert panels.probe_choices(settings, "mcp.mode", "dry-run") == ["dry-run", "guide", "drive"]
    assert panels.probe_choices(settings, "brief.time", "08:30") is None
    assert panels.probe_choices(settings, "pointer.guard_box", "") is None


def test_nested_patch():
    assert panels.nested_patch("history.keep_tasks", 50) == {"history": {"keep_tasks": 50}}


F_NONE = {"consent": False, "permissions": False}
F_CONSENT = {"consent": True, "permissions": False}
F_ALL = {"consent": True, "permissions": True}
