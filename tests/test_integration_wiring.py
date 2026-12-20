"""The Freefall port's wiring in Nova, headless: tools, hooks, migration, keyboard layout, instant commands.
No model, no network, no real input, nothing opened."""
import json
import threading
from types import SimpleNamespace

import pytest

from novakit.hands import capture
from novakit.hands import kblayout
from novakit.brain import brain as nova_brain  # noqa: E402
from novakit.brain import prompts as nova_prompts  # noqa: E402
from novakit.app import runtime as nova_runtime  # noqa: E402
from novakit.hands import screen_run as nova_screen_run  # noqa: E402
from novakit.app import startup as nova_startup  # noqa: E402
from novakit.brain import tools as nova_tools  # noqa: E402
from novakit.safety import rules as safety
from novakit.safety import approvals as safety_approvals
from novakit import settings as settings_mod


# ------------------------------------------------------------------ every tool the model sees
def test_every_tool_has_a_unique_name_and_a_valid_schema():
    names = [t["name"] for t in nova_tools.TOOLS]
    assert len(names) == len(set(names)), [n for n in names if names.count(n) > 1]
    for t in nova_tools.TOOLS:
        if "type" in t and "input_schema" not in t:        # provider-defined tools (the computer toolset)
            continue
        assert isinstance(t.get("description"), str) and t["description"].strip(), t["name"]
        sch = t["input_schema"]
        assert sch.get("type") == "object" and isinstance(sch.get("properties", {}), dict), t["name"]
        for req in sch.get("required", []):
            assert req in sch.get("properties", {}), (t["name"], req)
        json.dumps(t)
    assert sum(1 for t in nova_tools.TOOLS if t.get("strict")) <= 20
    for new in ("point", "hover", "inspect", "copy_region"):
        assert new in names or new in nova_screen_run.SCREEN_TOOLS, new
    assert not any("remote" in n for n in names)          # Mac only: no remote hands


def test_no_tool_text_mentions_windows_or_linux_clients():
    text = json.dumps(nova_tools.TOOLS) + nova_prompts.SYSTEM
    for word in ("Linux", "freefall-windows", "freefall-linux", "remote_screen"):
        assert word not in text, word


def test_point_is_offered_only_while_the_pointer_lane_is_on(tmp_path):
    b = nova_brain.Brain.__new__(nova_brain.Brain)
    b.settings = settings_mod.Settings(tmp_path / "s.json")
    assert "point" not in [t["name"] for t in b.tools()]
    b.settings.update({"pointer.grounder": "model"})
    assert "point" in [t["name"] for t in b.tools()]


def test_pointer_lane_is_none_at_once_while_off(tmp_path):
    b = nova_brain.Brain.__new__(nova_brain.Brain)
    b.settings = settings_mod.Settings(tmp_path / "s.json")
    b.computer = SimpleNamespace(screenshot=lambda: pytest.fail("no screenshot while the lane is off"))
    assert b._pointer_lane("the blue Send button") is None


# ------------------------------------------------------------------ startup pieces
def test_settings_migration_runs_once(tmp_path):
    s = settings_mod.Settings(tmp_path / "s.json")
    s.update({"capture.display": "pointer"})
    marker = tmp_path / "migrations.json"
    assert nova_startup.migrate_settings_once(s, marker) == ["capture.display pointer -> front"]
    assert s.get()["capture"]["display"] == "front"
    s.update({"capture.display": "pointer"})                # the user's own later choice stays
    assert nova_startup.migrate_settings_once(s, marker) == []
    assert s.get()["capture"]["display"] == "pointer"


def test_startup_log_names_the_real_model():
    args = SimpleNamespace(model="claude-opus-5-5")
    assert nova_startup.model_label(SimpleNamespace(vendor="anthropic"), args) == "anthropic claude-opus-5-5"
    label = nova_startup.model_label(SimpleNamespace(vendor="openrouter"), args)
    assert label.startswith("openrouter ") and "claude-opus-5-5" not in label


def test_keyboard_layout_is_never_read_off_the_main_thread(monkeypatch):
    monkeypatch.setattr(kblayout, "PROBE", None)
    calls = []
    monkeypatch.setattr(kblayout, "fingerprint", lambda probe=None: calls.append("fp") or ("a",))
    monkeypatch.setattr(kblayout, "build_table", lambda probe=None: calls.append("table") or {})
    box = {}

    def worker():
        box["main"] = kblayout.on_main_thread()
        box["refreshed"] = kblayout.refresh()
        box["probe"] = kblayout._probe(0, 0)
        box["table"] = kblayout._table()
    t = threading.Thread(target=worker)
    t.start()
    t.join(5)
    assert box["main"] is False and box["refreshed"] is False and box["probe"] == ""
    assert calls == [] and isinstance(box["table"], dict)


# ------------------------------------------------------------------ instant commands (bugs b, c, d)


# ------------------------------------------------------------------ safety and capture wiring


def test_drawings_stay_in_the_frame_only_when_visible_to_the_model():
    wins = [{"id": 1, "owner": "Nova", "pid": 7, "layer": capture.DRAWINGS_LEVEL, "name": capture.DRAWINGS_TITLE},
            {"id": 2, "owner": "Nova", "pid": 7, "layer": 0, "name": "Nova"},
            {"id": 3, "owner": "Safari", "pid": 9, "layer": 0, "name": "x"}]
    assert capture.plan(wins, own_pids=[7]) == ("windows", [3])
    assert capture.plan(wins, own_pids=[7], keep_drawings=True) == ("windows", [1, 3])


def test_return_and_esc_arm_while_a_yes_is_pending():
    n = nova_runtime.Nova.__new__(nova_runtime.Nova)
    ap = safety_approvals.Approvals(clock=lambda: 100.0)
    n.brain = SimpleNamespace(approvals=ap)
    assert n._approval_token() is None
    ap.ask("step:send", "Send the message", 1)
    assert n._approval_token() == ("approval", "step:send", 100.0)


def test_web_steps_are_judged_as_chrome_not_the_front_app(monkeypatch):
    from novakit.hands import apps
    from novakit.hands import axread
    from novakit.hands import fasthands
    seen = []
    fh = fasthands.FastHands(safety=lambda name, inp, ctx: seen.append(ctx) or {"verdict": "allow"}, web_only=True)
    monkeypatch.setattr(apps, "front_app", lambda: {"name": "Terminal", "pid": 1, "window_title": "zsh"})
    monkeypatch.setattr(axread, "focused_element", lambda: {"role": "AXTextArea"})
    fh._check("type", {"do": "type", "id": "w4", "text": "weather in Lisbon", "submit": True},
              {"role": "textbox", "title": "Search"})
    assert seen and seen[-1]["front_app"] == "Google Chrome"
    assert safety.check_action("type", {"text": "weather in Lisbon\n"},
                               {"front_app": "Google Chrome", "focused": {}})["verdict"] != "block"
