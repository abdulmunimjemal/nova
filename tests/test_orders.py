"""What is said to Nova itself (novakit/brain/decide/orders.py), and the tools that act on it. Fakes only: no model runs."""
import time
from types import SimpleNamespace

from novakit.brain import tools
from novakit.brain.compact import Compactor
from novakit.brain.decide import lines, orders
from novakit.voice.listen import listen_mode


def order(more=0.0, **p):
    return orders.Order({n: p.get(n, 0.0) for n in orders.NAMES}, more)


def test_the_kinds_of_stop_are_added_up():
    assert order(stop=0.2, wait=0.2).halt == "stop" and order(quiet=0.9).halt == "quiet"
    assert order(stop=0.2, other=0.8).halt is None and order(yes=0.9).halt is None
    assert order(stop=0.9).sure and not order(stop=0.5).sure


def test_words_the_bigger_model_reads_too():
    assert not order(stop=0.95).goes_on and not order(sleep=0.95, more=0.9).goes_on
    assert order(stop=0.95, more=0.9).goes_on          # "stop, open my mail instead"
    assert order(stop=0.5).goes_on                     # may not have been a stop at all
    assert order(quiet=0.95).goes_on                   # for how long


def test_only_the_bare_word_counts_without_a_model():
    assert orders.without_model("Stop!").halt == "stop"
    assert orders.without_model("stop the timer") is None and orders.read(None) is None


def test_lines_not_worth_saying():
    def decider(**p):
        got = {"does": {o: p.get(o[:4].strip().lower(), 0.0) for o in (lines.KEEP, lines.LEAVE, lines.SCREEN)}}
        return SimpleNamespace(ask_choice=lambda *a: SimpleNamespace(wait=lambda t: got))
    assert lines.unwanted(decider(asks=0.8), "play the song", "Shall I press play?", False) == "a permission question"
    assert lines.unwanted(decider(only=0.8), "add a row", "The sheet shows Rent.", True) == "screen description"
    assert lines.unwanted(decider(give=0.8), "add a row", "Added Internet, 60.", True) is None
    assert lines.unwanted(decider(only=0.8), "what is on it?", "The sheet shows Rent.", False) is None      # not asked about
    assert lines.unwanted(None, "x", "Shall I?", True) is None


def test_the_listening_tool():
    quiet, modes = [], []
    nova = SimpleNamespace(quiet_for=quiet.append, listen_mode=SimpleNamespace(set=lambda m, *a, **k: modes.append(m)))
    b = SimpleNamespace(nova=nova, fresh_requested=False)
    run = lambda **k: tools.BrainToolsMixin.run_listening_tool(b, k)  # noqa: E731
    assert "60 minutes" in run(mode="quiet", minutes=60) and "until they tell you" in run(mode="quiet")
    run(mode="talk")
    assert quiet == [60.0, None, 0]
    run(mode="everything")
    run(mode="when_called")
    assert modes == [listen_mode.ACTIVE, listen_mode.PASSIVE]
    run(mode="new_topic")
    assert b.fresh_requested


def test_quitting_an_app_passes_the_gate(monkeypatch):
    done = []
    monkeypatch.setattr(tools.instant, "quit_app", lambda a: done.append(a) or True)
    b = SimpleNamespace(gate_instant=lambda inst, said, asked: None if said == "quit Notes" else "That one needs your yes.",
                        task_words=lambda: b.said, _asked_for=None, said="quit Notes")
    assert tools.BrainToolsMixin.run_mac_tool(b, {"do": "quit_app", "app": "Notes"}) == "Done: Notes."
    b.said = "tidy up"
    assert "needs your yes" in tools.BrainToolsMixin.run_mac_tool(b, {"do": "quit_app", "app": "Notes"}) and done == ["Notes"]


def test_a_short_talk_is_not_compacted():
    c = Compactor(lambda: None, lambda: "m", lambda: 60000, log=lambda *_: None)
    talk = [{"role": r, "content": "a few words"} for r in ("user", "assistant")] * 10
    assert not c.maybe_start(talk)


def test_quiet_until_told():
    from novakit.app.commands import CommandsMixin
    from novakit.app.conversation import ConversationMixin
    n = type("N", (CommandsMixin, ConversationMixin), {})()
    n.overlay = SimpleNamespace(state=lambda *a: None, caption=lambda *a: None)
    n.audio = SimpleNamespace(flush=lambda: None)
    n.quiet_for(None)
    assert n.is_quiet() and n.quiet_until > time.time() + 10 ** 6
    n.quiet_for(0)
    assert not n.is_quiet()


def test_go_to_sleep_takes_a_time():
    b = SimpleNamespace(nova=None, sleep_requested=False, sleep_minutes=0.0)
    run = lambda **k: tools.BrainToolsMixin._run_tool(b, "go_to_sleep", k)  # noqa: E731
    assert "for 10 minutes" in run(minutes=10) and b.sleep_requested and b.sleep_minutes == 10
    assert "minutes" not in run() and b.sleep_minutes == 0
    assert "minutes" not in run(minutes="soon") and b.sleep_minutes == 0
