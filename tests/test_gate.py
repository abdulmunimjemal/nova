"""The one gate between a round's reply and the voice: what it lets out, and that a dropped round says nothing."""
import queue

from novakit.core.gate import Gate


def said(g):
    out = []
    while (s := g.get()) is not None:
        out.append(s)
    return out


def feed(q, *items):
    for x in items:
        q.put(x)
    q.put(None)


def test_a_round_the_quick_check_drops_says_nothing_and_the_check_runs_once():
    asked = []
    g = Gate(opens=lambda: asked.append(1) or False)
    feed(g, "Sure.", "Here it is.")
    assert said(g) == [] and g.get() is None and asked == [1]


def test_an_open_gate_passes_every_sentence_as_it_comes():
    g = Gate(opens=lambda: True)
    feed(g, "One.", "Two.")
    assert said(g) == ["One.", "Two."]


def test_held_sentences_go_to_the_judge_once_and_then_pass_through():
    src, seen = queue.Queue(), []
    g = Gate(source=src, holds=lambda gate: not gate.held, judge=lambda gate, items: seen.append(items) or items)
    g.put("First.")                                          # the stream writes through the gate to its source
    g.put("Second.")
    src.put(None)
    assert said(g) == ["First.", "Second."] and seen == [["First."]]


def test_an_empty_verdict_drops_the_rest_of_the_reply_too():
    src = queue.Queue()
    g = Gate(source=src, holds=lambda gate: not gate.held, judge=lambda gate, items: [])
    feed(src, "Not now.", "Nor this.", "Nor this either.")
    assert said(g) == [] and src.empty()


def test_only_kept_items_are_held_and_a_reply_with_none_says_nothing():
    g = Gate(holds=lambda gate: True, judge=lambda gate, items: items, keep=lambda s: isinstance(s, str))
    feed(g, {"marker": 1}, "Done.")
    assert said(g) == ["Done."]
    g = Gate(holds=lambda gate: True, judge=lambda gate, items: 1 / 0, keep=lambda s: isinstance(s, str))
    feed(g, {"marker": 1})
    assert said(g) == []                                     # nothing held: the judge is not even asked
