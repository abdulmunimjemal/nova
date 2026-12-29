"""One simple step done by the model on this Mac: what it may choose from, and what Nova does with the choice."""
import time
import types

import pytest

from novakit.hands import act_result
from novakit.app import commands
from novakit.brain.decide import direct, local
from novakit.hands import apps, axmenu, keynames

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
    def __init__(self, tmp_path, want, apps=("Sketch",), act=act_result.ActResult("done", "picked it", act_result.DONE), settings=None):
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
    n = Nova(tmp_path, "Menu: File > New Tab", act=act_result.ActResult("failed", "no menu item File > New Tab", act_result.DONE))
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


@pytest.mark.parametrize("said", ["chose File > Not Found Items", "closed the 'Could not connect' notice"])
def test_a_step_that_worked_is_done_whatever_its_words_say(tmp_path, said):
    """The status of the act result decides, never Nova's own words read back (a menu can be called Not Found Items)."""
    n = Nova(tmp_path, "Menu: File > New Tab", act=act_result.ActResult("done", said, act_result.DONE))
    assert n.do_step(n.own_step("open a new tab"), "open a new tab")


def asked_to_show(want, show=0.9, share=0.98):
    """The model's answers when it leans to `want` and reads the request as "show me", not "do it"."""
    opts = direct.options("where is the export button", "Sketch", [{"id": "e7", "role": "button", "title": "Export"}],
                          {}, local.prune, local.short_line)
    sure = Picks(want).choose("", direct.questions(opts))
    sure["do"][want] = share
    sure["how"] = {"Do it for them": 1 - show, "Show them where or how": show}
    return opts, sure


def test_asked_where_a_control_is_it_is_shown_and_never_clicked(tmp_path):
    opts, sure = asked_to_show("On the screen: " + local.short_line({"id": "e7", "role": "button", "title": "Export"}))
    assert direct.pick(sure, opts)["do"] == ("show", "e7")
    n = Nova(tmp_path, "Undo")
    n.brain.run_guide = lambda inp: n.ran.append(("guide", inp)) or "Guiding 1 steps."
    n._picked = {"what": "On the screen: button 'Export'"}
    assert n.do_step(("show", "e7"), "where is the export button")
    (_, inp), = [r for r in n.ran if r[0] == "guide"]
    assert inp["quiet"] and inp["steps"][0]["id"] == "e7" and inp["steps"][0]["expect"] == "click"
    assert not [r for r in n.ran if r[0] == "act"]


def test_a_guess_is_never_shown():
    """Showing needs the sureness doing needs: a guessed control boxed on the screen puts Nova in guide mode, where it
    can no longer do what was asked (it once boxed a chat for "attach this file to my notes")."""
    opts, sure = asked_to_show("On the screen: " + local.short_line({"id": "e7", "role": "button", "title": "Export"}))
    assert direct.pick(sure, opts, limit=99)["do"] is None


def test_a_shown_control_is_said_in_plain_words():
    assert commands.spoken_name("On the screen: Button '\u200eMy notes (You)'") == "My notes (You)"
    assert commands.spoken_name('On the screen: Link "Settings" disabled') == "Settings"


def test_asked_how_to_do_something_that_is_not_a_control_on_screen_the_model_takes_it():
    opts, sure = asked_to_show("Undo")
    assert direct.pick(sure, opts)["do"] is None


def test_a_control_that_cannot_be_shown_goes_to_the_model(tmp_path):
    n = Nova(tmp_path, "Undo")
    n.brain.run_guide = lambda inp: "Error: step 1 (e7) is not on screen now."
    assert not n.do_step(("show", "e7"), "where is the export button")


class Talk(Nova, __import__("novakit.app.conversation", fromlist=["x"]).ConversationMixin):
    """Nova with the light chat check, on a model that hears only talk."""


@pytest.mark.parametrize("show, chat", [(0.1, True), (0.9, False)])
def test_wanting_to_be_shown_is_never_light_chat(tmp_path, show, chat):
    n = Talk(tmp_path, direct.ANSWER)
    n._seen = lambda: True
    real = n.model.choose
    n.model.choose = lambda state, qs: {**real(state, qs), "how": {"Do it for them": 1 - show, "Show them where or how": show}}
    assert n.light_chat("where is the new tab button") is chat


def test_talk_to_someone_else_stays_light_even_when_it_sounds_like_showing(tmp_path):
    """Only a request to Nova is kept off the light path for showing; talk with someone else in the room is not."""
    n = Talk(tmp_path, direct.ANSWER)
    n._seen = lambda: True
    real = n.model.choose
    n.model.choose = lambda state, qs: {**real(state, qs), "how": {"Do it for them": 0.1, "Show them where or how": 0.9},
                                        "who": {"The computer": 0.1, "Somebody else, or themselves": 0.9}}
    assert n.light_chat("here it is, how much cash was it")
