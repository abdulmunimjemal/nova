"""Orders said to Nova itself (novakit/brain/decide/orders.py), and the gate on quitting an app. Fakes only."""
from types import SimpleNamespace

from novakit.brain import tools
from novakit.app import instant
from novakit.brain.decide import orders


def order(more=0.0, **p):
    return orders.Order({n: p.get(n, 0.0) for n in orders.NAMES}, more)


def test_stop_scores_add_up_and_more_words_go_on():
    assert order(stop=0.2, wait=0.2).halt == "stop" and order(stop=0.2, other=0.8).halt is None
    assert order(stop=0.9).sure and not order(stop=0.5).sure
    assert not order(stop=0.95).goes_on and order(stop=0.95, more=0.9).goes_on
    assert orders.read(None) is None


def test_quitting_an_app_passes_the_gate(monkeypatch):
    done = []
    monkeypatch.setattr(instant, "quit_app", lambda a: done.append(a) or True)
    b = SimpleNamespace(gate_instant=lambda inst, said, asked: None if said == "quit Notes" else "needs your yes",
                        task_words=lambda: b.said, _asked_for=None, said="quit Notes")
    tools.BrainToolsMixin.run_mac_tool(b, {"do": "quit_app", "app": "Notes"})
    b.said = "tidy up"
    assert "needs your yes" in tools.BrainToolsMixin.run_mac_tool(b, {"do": "quit_app", "app": "Notes"}) and done == ["Notes"]


def test_the_models_answers_become_an_order():
    """The local model's probabilities for each wish, in the order it was asked, decide what is done at once."""
    wants = dict(zip(orders.WANTS[1], (0.0, 0.0, 0.0, 0.0, 0.9, 0.05, 0.05, 0.0, 0.0)))
    yes = orders.read({"wants": wants, "more": dict(zip(orders.MORE[1], (0.0, 0.0, 1.0)))})
    assert yes.yes and yes.halt is None
    wants = dict(zip(orders.WANTS[1], (0.85, 0.05, 0.0, 0.0, 0.0, 0.0, 0.0, 0.1, 0.0)))
    stop = orders.read({"wants": wants, "more": dict(zip(orders.MORE[1], (0.9, 0.1, 0.0)))})
    assert stop.halt == "stop" and stop.sure and not stop.yes and not stop.goes_on
