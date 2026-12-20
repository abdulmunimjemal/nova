"""One simple step done by the model on this Mac: what it may choose from, and what Nova does with the choice."""
import time
import types

import pytest

from novakit.app import commands
from novakit.brain.decide import direct, local
from novakit.hands import apps, axmenu, keynames
from novakit.settings import decider as decider_settings

MENUS = [{"path": ["File", "New Tab"], "keys": "cmd+t", "enabled": True},
         {"path": ["File", "Export as PDF"], "keys": "", "enabled": True},
         {"path": ["Edit", "Paste Special"], "keys": "cmd+b", "enabled": False}]


def options(text="open a new tab", **kw):
    return direct.options(text, "Sketch", [{"id": "e1", "role": "AXButton", "title": "'Share'"}], {"Notes": "Notes"}, local.prune,
                          local.short_line, **kw)


@pytest.mark.parametrize("char, modifiers, code, keys", [
    ("T", 0, None, "cmd+t"), ("Z", 1, None, "shift+cmd+z"), ("F", 4, None, "ctrl+cmd+f"), ("", 10, 123, "option+left"),
    (None, 0, None, ""), ("\x7f", 0, None, "")])
def test_a_menu_items_own_shortcut_can_be_pressed(char, modifiers, code, keys):
    assert axmenu.menu_keys(char, modifiers, code) == keys
    assert not keys or keynames.parse_combo(keys)


def test_invisible_marks_in_a_menu_title_do_not_hide_it():
    assert axmenu.plain_title("\u200eText Size") == "Text Size" and axmenu.menu_title("\u200eText Size...") == "text size"


def test_the_apps_own_commands_are_offered_and_take_the_place_of_the_same_general_key():
    got = options(commands=MENUS)
    assert got["Menu: File > New Tab"] == ("menu", ["File", "New Tab"]) and "New tab" not in got
    assert "Menu: File > Export as PDF" in got and "Menu: Edit > Paste Special" not in got      # greyed out
    assert "New tab" in options()                                                               # menus not read: the general key


def test_a_learned_task_is_offered_in_the_words_it_was_learned_with():
    r = {"id": "r1", "request": "get my week ready"}
    assert options("prepare the week", learned=[r])["Do again what worked before: get my week ready"] == ("learned", r)


class Picks:
    """A decision model that always picks the option it was given."""

    def __init__(self, want, when="Now"):
        self.want, self.when, self.asked = want, when, []

    def choose(self, state, questions):
        self.asked.append((state, questions))
        sure = {n: {o: 0.02 / len(opts) for o in opts} for n, (_q, opts) in questions.items()}
        sure["do"][self.want] = sure["count"]["One thing"] = sure["who"]["The computer"] = sure["when"][self.when] = 0.98
        return sure

    def answer(self, question, text, context=""):
        return {"yes": 1.0, "no": 0.0}

    def close(self):
        pass


class Nova(commands.CommandsMixin):
    def __init__(self, tmp_path, want, apps=("Sketch",), act="Done: picked it", settings=None):
        self.apps, self.ran, self.looks = list(apps), [], 0
        self.model = Picks(want)
        self.decider = local.LocalDecider(settings or {}, backend_factory=lambda name: self.model, log_path=tmp_path / "s.jsonl")
        self.brain = types.SimpleNamespace(
            front_app_name=lambda: self.apps.pop(0) if len(self.apps) > 1 else self.apps[0], settings=types.SimpleNamespace(get=dict),
            recipes=types.SimpleNamespace(all=lambda: [{"id": "r1", "request": "get my week ready", "slots": [], "fails": 0}]),
            run_tool=lambda name, inp: self.ran.append((name, inp)) or act)
        self._pre = {"t": time.time(), "view": "", "commands": MENUS}
        self.overlay = types.SimpleNamespace(state=lambda s: None)
        self.follow_up_s = lambda: 5
        self._remember_instant = lambda q, said: self.ran.append(("told the model", said))
        self._asked_line = lambda: ""

    def _look(self):
        self.looks += 1
        self._pre = {"t": time.time(), "view": "", "commands": MENUS}


@pytest.fixture(autouse=True)
def no_installed_apps(monkeypatch):
    monkeypatch.setattr(direct, "apps", lambda handlers=True: {"Notes": "Notes"})


def test_a_menu_command_runs_through_the_same_checked_tool_as_the_models_steps(tmp_path):
    n = Nova(tmp_path, "Menu: File > New Tab")
    do = n.own_step("open a new tab")
    assert do == ("menu", ["File", "New Tab"]) and n.do_step(do, "open a new tab")
    assert n.ran[0] == ("act", {"steps": [{"do": "menu_pick", "path": "File > New Tab"}], "app": "Sketch"})


def test_a_step_that_did_not_work_goes_to_the_model(tmp_path):
    n = Nova(tmp_path, "Menu: File > New Tab", act="Done: no menu item File > New Tab")
    assert not n.do_step(n.own_step("open a new tab"), "open a new tab")


def test_it_decides_again_when_another_app_came_to_the_front(tmp_path):
    n = Nova(tmp_path, "Menu: File > New Tab", apps=("Sketch", "Maps"))
    assert n.own_step("open a new tab")
    assert n.looks == 1 and [s.splitlines()[0] for s, _ in n.model.asked] == ["Program in front: Sketch", "Program in front: Maps"]


def test_words_asked_about_early_are_not_asked_again(tmp_path):
    n = Nova(tmp_path, "Menu: File > New Tab")
    n.ask_step("Open a new tab")
    assert n.own_step("open a new tab.") and len(n.model.asked) == 1
    assert n.own_step("open a new tab") and len(n.model.asked) == 2          # said again: a new request


def test_a_task_learned_in_other_words_is_known_again(tmp_path):
    kind, recipe = Nova(tmp_path, "Do again what worked before: get my week ready").own_step("prepare the week")
    assert kind == "learned" and recipe["id"] == "r1"


def test_switched_off_or_left_to_the_bigger_model(tmp_path):
    assert Nova(tmp_path, direct.MORE).own_step("plan my week") is None
    off = Nova(tmp_path, "Menu: File > New Tab", settings={"decider": {"steps": "off"}})
    assert off.own_step("open a new tab") is None and not off.model.asked


def test_saved_old_models_move_to_the_one_decision_model(tmp_path):
    from novakit.settings import Settings
    p = tmp_path / "settings.json"
    for old in decider_settings.OLD_MODELS:
        p.write_text('{"decider": {"model": "%s", "intent_model": "%s"}}' % (old, old))
        assert decider_settings.config(Settings(p))["load_model"] == decider_settings.DEFAULT_MODEL


def test_a_saved_old_default_does_not_keep_nova_from_working_while_the_user_talks(tmp_path):
    from novakit.settings import Settings
    p = tmp_path / "settings.json"
    for saved, used in (("instant", "work"), ("stop", "stop"), ("off", "off")):
        p.write_text('{"speech": {"act_early": "%s"}}' % saved)
        assert Settings(p).get()["speech"]["act_early"] == used


def test_the_bigger_model_gets_the_apps_real_shortcuts_once_per_conversation(monkeypatch):
    from novakit.hands import screen_run
    b = screen_run.ScreenRunMixin.__new__(screen_run.ScreenRunMixin)
    b._shortcuts_told, b.session_id = set(), 1
    monkeypatch.setattr(apps, "front_app", lambda: {"name": "Sketch", "pid": 5})
    monkeypatch.setattr(axmenu, "menu_commands", lambda pid: MENUS if pid == 5 else [])
    said = b.shortcuts("Sketch")
    assert "New Tab cmd+t" in said and "Export as PDF" not in said      # only what has a shortcut
    assert b.shortcuts("sketch") == ""
    b.session_id = 2
    assert b.shortcuts("Sketch")


def test_what_is_for_later_is_no_step_for_now():
    opts = options("open Sketch")
    for when, do in (("Now", opts["Undo"]), (direct.BESIDE["when"][1][1], None)):      # "in an hour, open Sketch"
        got = direct.pick(Picks("Undo", when).choose("", direct.questions(opts)), opts)
        assert got["do"] == do and got["best"] == opts["Undo"]
