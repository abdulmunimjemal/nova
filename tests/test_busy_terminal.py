"""Typing into a terminal tab that runs a program (an agent session, an editor) asks, unless the user told Nova to
type there: then that request is the yes (an instruction for their own agent)."""
from novakit.safety import relaxed, rules


def _ctx(title, app="Warp", task=""):
    return {"front_app": app, "window_title": title, "focused": {"role": "AXTextArea"}, "secure_input": False,
            "platform": "macos", "task": task}


def test_agent_session_tab_asks_and_names_the_way_out():
    v = rules._type("git log -3\n", _ctx("◐ Caramel 2 local setup"))
    assert v["verdict"] == "ask" and "cmd+t" in v["reason"]
    assert rules._type("ls", _ctx("vim notes.txt", app="Terminal"))["verdict"] == "ask"


def test_shell_tab_is_not_stopped_by_it():
    v = rules._type("ls", _ctx("~/code"))
    assert v["verdict"] != "block"


def test_told_to_type_into_the_agent_session_it_types():
    for task in ("Click that and start typing", "tell it to use the latest GPT model",
                 "type use the latest model into Warp and send it"):
        ctx = _ctx("◐ Codex session", task=task)
        v = rules._type("use the latest available GPT model\n", ctx)
        assert relaxed.apply(v, "type", {"text": "x"}, ctx, "relaxed", asked=lambda *_: True)["verdict"] == "allow", task


def test_not_asked_to_type_it_still_asks():
    ctx = _ctx("◐ Codex session", task="what is on my screen")
    v = rules._type("ls\n", ctx)
    assert relaxed.apply(v, "type", {"text": "ls"}, ctx, "relaxed")["verdict"] == "ask"
    ctx["task"] = "type ls"
    assert relaxed.apply(v, "type", {"text": "ls"}, ctx, "careful")["verdict"] == "ask"   # careful keeps asking


def test_quit_said_out_loud_is_the_yes():
    v = {"verdict": "ask", "reason": "quits excel, which can lose unsaved work"}
    assert relaxed.apply(v, "quit", {}, {"task": "Quit Excel"}, "relaxed", asked=lambda *_: True)["verdict"] == "allow"
    assert relaxed.apply(v, "quit", {}, {"task": "Quit Excel"}, "careful")["verdict"] == "ask"


def test_router_never_calls_a_broken_step_done():
    from novakit.app.commands import _ACT_FAILED
    assert _ACT_FAILED.search("Done: no menu item Excel > Quit Microsoft Excel in this app")
    assert not _ACT_FAILED.search("Done: clicked e12; typed into e7")


def test_quit_finds_the_running_app_by_part_of_its_name(monkeypatch):
    from novakit.app import instant

    class App:
        def __init__(self, n):
            self.n = n

        def localizedName(self):
            return self.n

        def activationPolicy(self):
            return 0

    apps = [App("Microsoft Excel"), App("Microsoft Word"), App("Preview")]
    assert instant.running_app("excel", apps).localizedName() == "Microsoft Excel"
    assert instant.running_app("microsoft", apps) is None          # two match: ambiguous, the model asks
    assert instant.running_app("keynote", apps) is None


def test_outline_lines_show_their_place():
    from novakit.hands.axtable import format_ax
    out = format_ax({"name": "Keynote"}, [{"id": "e1", "role": "AXTextArea", "title": "Eggs", "row": "line 6, level 0"}], None)
    assert "(outline line 6, level 0)" in out


def test_return_in_a_terminal_runs_when_asked_to_type_and_run():
    from novakit.safety import relaxed
    v = {"verdict": "ask", "reason": "Return runs the command in the terminal"}
    out = relaxed.apply(v, "key", {"text": "return"}, {"task": "In the terminal, type print(6 * 7) and run it"}, "relaxed", asked=lambda *_: True)
    assert out["verdict"] == "allow"
    assert relaxed.apply(v, "key", {"text": "return"}, {"task": "what time is it"}, "relaxed", asked=lambda *_: False)["verdict"] == "ask"


def test_terminal_text_is_read_from_its_end():
    from novakit.hands.axtable import format_ax, tail_text
    t = tail_text("Last login: Fri\n" + "\n" * 20 + "x" * 200 + "\n>>> print(6 * 7)\n42\n>>> ", 40)
    assert t.startswith("...") and t.rstrip().endswith(">>>") and "42" in t
    out = format_ax({"name": "Terminal"}, [{"id": "e1", "role": "AXTextArea", "title": "", "value": t}], None)
    assert "42" in out


def test_clipboard_text_hook():
    from novakit.hands import clipboard

    class IO:
        v = "mine"

        def get(self):
            return self.v

        def set(self, t):
            self.v = t
            return True

    clipboard.TEXT_IO = IO()
    try:
        assert clipboard.get_text() == "mine" and clipboard.set_text("x") and clipboard.get_text() == "x"
    finally:
        clipboard.TEXT_IO = None


def test_router_close_that_raises_a_question_is_not_called_done():
    from novakit.app import commands
    assert commands._closes([{"do": "key", "keys": "cmd+w"}]) and not commands._closes([{"do": "key", "keys": "cmd+s"}])
    assert commands._question_up("Terminal", 0, lambda **k: [{"role": "AXButton", "title": "Terminate", "layer": "sheet"}])
    assert not commands._question_up("Terminal", 0, lambda **k: [{"role": "AXButton", "title": "OK"}])
