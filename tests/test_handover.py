"""Which steps the model on this Mac does itself and which it hands over, learned from how they went (no model, no real input)."""
import json
import types

import pytest

from novakit.hands import act_result
from novakit.brain.decide import handover, local
from novakit.brain.recipes import MAX_FAILS, Recipes
from tests.test_own_steps import MENUS, Nova as Base, no_installed_apps  # noqa: F401

TAB = "Menu: File > New Tab"


class Nova(Base):
    """One whose model also says whether the last step was wrong."""

    def __init__(self, tmp_path, want=TAB, went=handover.FINE, share=0.98, **kw):
        super().__init__(tmp_path, want, **kw)
        self.went, self.share, plain = went, share, self.model.choose
        self.brain.private_why, self.brain.moves = lambda app: None, []

        def choose(state, questions):
            if "went" in questions:
                return {"went": {o: 0.9 if o == self.went else 0.05 for o in handover.QUESTIONS["went"][1]}}
            p = plain(state, questions)
            p["count"]["One thing"], p["count"]["Two or more things"] = self.share, 1 - self.share
            return p
        self.model.choose = choose

    def ask(self, words):
        """One request: what the bigger model is told about the last step, and whether this Mac did it."""
        wrong = self.was_wrong(words)
        do = self.own_step(words)
        return wrong, bool(do and not wrong and self.do_step(do, words))


def test_a_step_that_was_wrong_goes_to_the_bigger_model_now_and_next_time(tmp_path):
    n = Nova(tmp_path)
    assert n.ask("open a new tab") == ("", True)
    n.went = handover.WRONG
    told, done = n.ask("no, a new window")
    assert "open a new tab" in told and TAB in told and not done
    assert n.ask("open a new tab") == ("", False)                          # handed over the next time
    assert Nova(tmp_path).ask("open a new tab") == ("", False)             # and after a restart


def test_one_lesson_is_about_that_step_and_hardly_about_the_rest(tmp_path):
    h = handover.Handover(tmp_path / "h.json")
    h.learn("Sketch", TAB, 40, over=3.0, good=False)
    assert 3.0 + h.lean("Sketch", TAB, 40) < 0 and h.lean("Sketch", "Undo", 40) > -1.0 and h.lean("Maps", TAB, 4) == 0


def test_the_same_step_once_more_or_the_next_thing_keeps_it_here(tmp_path):
    n = Nova(tmp_path)
    assert [n.ask("open a new tab")[1] for _ in range(4)] == [True] * 4
    assert n.decider.handover.lean("Sketch", TAB, 0) >= 0


def test_when_the_bigger_model_does_the_step_it_had_in_mind_it_does_it_itself_next_time(tmp_path):
    n = Nova(tmp_path, share=0.008)                                         # not quite sure: hands over
    assert n.ask("open a new tab") == ("", False) and -handover.MOST["step"] < n._picked["over"] < 0
    n.brain.moves = [("act", {"steps": [{"do": "key", "keys": "cmd+t"}]}, "")]      # its shortcut is the same step
    n.note_model_step("open a new tab")
    n.brain.moves = []
    assert n.ask("open a new tab") == ("", True)


def test_it_learns_nothing_from_a_different_step_or_from_several():
    pick = {"best": ("menu", ["File", "New Tab"]), "what": TAB, "keys": "cmd+t"}
    same = lambda *moves: handover.same_step(pick, list(moves), local.short_line, local.candidates)
    act = lambda **s: ("act", {"steps": [s]}, "")
    assert same(act(do="menu_pick", path="File > New Tab\u2026")) and same(act(do="key", keys="cmd+t"))
    assert not same(act(do="key", keys="cmd+n")) and not same() and not same(act(do="key", keys="cmd+t"), act(do="key", keys="cmd+t"))
    view = "App: Sketch | window: A\ne5 Button 'Share'"
    share = {"best": ("click", "e1"), "what": "On the screen: " + local.short_line(local.candidates(view)[0])}
    assert handover.same_step(share, [("act", {"steps": [{"do": "click", "id": "e5"}]}, view)], local.short_line, local.candidates)
    notes = {"best": ("step", ("open_app", "Notes", "opened Notes")), "what": "Open the app Notes"}
    assert handover.same_step(notes, [("open_app", {"name": "notes"}, "")], local.short_line, local.candidates)


def test_the_same_keys_written_another_way_are_the_same_step():
    pick = {"best": ("menu", ["File", "Export"]), "what": "Menu: File > Export", "keys": "alt+cmd+E"}
    moved = [("act", {"steps": [{"do": "key", "keys": "Cmd + Option + e"}]}, "")]
    assert handover.same_step(pick, moved, local.short_line, local.candidates)


def test_talk_stays_talk_however_much_was_learned(tmp_path):
    h = handover.Handover(tmp_path / "h.json")
    for _ in range(50):
        h.learn("Sketch", TAB, 40, over=-1.0, good=True)
    assert h.lean("Sketch", TAB, 40) == handover.MOST["step"]


def test_a_step_that_failed_counts_and_one_that_waits_for_a_yes_does_not(tmp_path):
    n = Nova(tmp_path, act=act_result.ActResult("failed", "could not press File > New Tab", act_result.DONE))
    assert not n.ask("open a new tab")[1] and n.decider.handover.lean("Sketch", TAB, 0) < 0
    m = Nova(tmp_path / "b", act=act_result.note("needs_yes", "Needs a spoken yes from Sam: closing"))
    assert not m.ask("open a new tab")[1] and not m.decider.handover.by


def test_words_much_later_say_nothing_about_the_step(tmp_path):
    n = Nova(tmp_path)
    n.ask("open a new tab")
    n._did["t"] -= handover.LISTEN_S + 1
    n.went = handover.WRONG
    assert n.was_wrong("no") == "" and not n.decider.handover.by


def test_only_numbers_are_kept_never_names_or_words(tmp_path):
    n = Nova(tmp_path)
    n.ask("open a new tab")
    n.was_wrong("thanks")
    text = n.decider.handover.path.read_text()
    assert json.loads(text)["by"] and "Tab" not in text and "Sketch" not in text and "thanks" not in text


def test_a_saved_routine_that_was_wrong_is_not_replayed_again(tmp_path):
    n = Nova(tmp_path, went=handover.WRONG)
    r = n.brain.recipes = Recipes(tmp_path / "r.json")
    r.data["recipes"] = [{"id": "r1", "request": "start my day", "tokens": ["start", "my", "day"], "pattern": "", "slots": [], "fails": 0}]
    n._note_did("start my day", None, own=True, what="the saved routine for 'start my day'", recipe="r1")
    assert n.was_wrong("not that") and r.all()[0]["fails"] == MAX_FAILS


def test_the_bigger_model_gets_the_nearest_commands_with_their_keys(tmp_path):
    n = Nova(tmp_path, want=TAB, share=0.001)
    assert n.own_step("new tab and write a poem") is None
    assert "File > New Tab (cmd+t)" in n.near_commands() and "Paste Special" not in n.near_commands()      # greyed out
    n.brain.private_why = lambda app: "private"
    assert n.near_commands() == ""


def test_a_task_with_menu_commands_becomes_a_routine(tmp_path):
    r = Recipes(tmp_path / "r.json", retry_wait=0)
    view = "App: Sketch | window: A\ne1 Button 'Share'"
    rec = r.recorder("tidy the page")
    for step in ({"do": "menu_pick", "path": ["Edit", "Select All"]}, {"do": "menu_pick", "path": "Format > Align Left"}):
        rec.step("Sketch", None, view, step)
    assert rec.finish(True, view)
    acts = []
    hands = types.SimpleNamespace(see=lambda app: view, act=lambda steps, app: acts.extend(steps) or
                                  act_result.ActResult("done", "chose it", act_result.DONE, view))
    ok, _, whole = r.replay(*r.match("tidy the page"), hands)
    assert ok and whole and [a["path"] for a in acts] == ["Edit > Select All", "Format > Align Left"]


@pytest.mark.parametrize("said", ["Format > Align Left is not offered here", "the app beeped and did nothing",
                                  "chose Format > Align Left"])        # what the hands said plays no part
def test_a_menu_command_that_did_not_work_stops_the_routine_and_the_quick_step(tmp_path, said):
    r = Recipes(tmp_path / "r.json", retry_wait=0)
    view = "App: Sketch | window: A\ne1 Button 'Share'"
    rec = r.recorder("tidy the page")
    for step in ({"do": "menu_pick", "path": ["Edit", "Select All"]}, {"do": "menu_pick", "path": "Format > Align Left"}):
        rec.step("Sketch", None, view, step)
    assert rec.finish(True, view)
    failed = act_result.ActResult("failed", said, act_result.DONE, view)
    hands = types.SimpleNamespace(see=lambda app: view, act=lambda steps, app: failed)
    ok, text, whole = r.replay(*r.match("tidy the page"), hands)
    assert not ok and not whole and said in text and r.all()[0]["fails"] == 1
    n = Nova(tmp_path / "n", act=failed)
    assert not n.ask("open a new tab")[1]
