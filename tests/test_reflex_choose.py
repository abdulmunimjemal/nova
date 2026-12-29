"""react with choose: each item read, a quick choice made by the local model, that answer's control clicked. A pretend
screen and a pretend model; nothing real is read, asked or clicked."""
from novakit.hands import reflex_choose as RC
from novakit.hands.act_state import NEXT, STOP, ActRun, Step


class Stream:
    """Items shown one at a time; clicking a control records the answer and shows the next item."""

    def __init__(self, items):
        self.items, self.i, self.answers = list(items), 0, []

    def text(self, x, y):
        return self.items[self.i] if self.i < len(self.items) else ""


class Chooser:
    """Answers by a rule over what it is told, like the local model would, and records each situation."""

    def __init__(self, rule):
        self.rule, self.asked = rule, []

    def ask_choice(self, state, questions):
        self.asked.append(state)
        probs = self.rule(state, questions["pick"][1])
        return type("A", (), {"wait": lambda self, t: None if probs is None else {"pick": probs}})()


class Hands:
    mode = "drive"

    def __init__(self, stream, chooser, stop_after=None, controls=("SEEN", "NEW")):
        self.stream, self.chooser, self.stop_after, self.controls, self.calls = stream, chooser, stop_after, controls, 0

    def _to_global(self, x, y):
        return x, y

    def _stop_reason(self, *a, **k):
        self.calls += 1
        return "Esc was pressed twice" if self.stop_after and self.calls > self.stop_after else None

    def resolve_target(self, words, pid, typing=False):
        return {"id": f"e:{words}"} if words in self.controls else {"error": "not found"}


def _run(hands, monkeypatch, **fields):
    monkeypatch.setattr(RC, "_read", hands.stream.text)
    run = ActRun(hands, "")
    run.log, run.until_still = [], lambda *a, **k: None

    def click_step(r, step):
        assert step.do == "click"                                # an ordinary click step on the control
        hands.stream.answers.append(step.get("id").split(":", 1)[1])
        hands.stream.i += 1
        return NEXT
    step = {"do": "react", "choose": "SEEN if shown before, NEW if not", "options": ["SEEN", "NEW"], "x": 5, "y": 5,
            "idle": 0.5, **fields}
    return run, RC.react_choose(run, Step(step, "react", ""), click_step)


def seen_rule(state, labels):
    before = "Shown before: yes" in state
    return {"SEEN": 0.9, "NEW": 0.1} if before else {"SEEN": 0.1, "NEW": 0.9}


def test_each_item_gets_the_answer_of_the_local_model_and_repeats_are_told_to_it(monkeypatch):
    stream = Stream(["apple", "river", "apple", "apple", "candle", "river"])
    chooser = Chooser(seen_rule)
    run, out = _run(Hands(stream, chooser), monkeypatch)
    assert out == NEXT and stream.answers == ["NEW", "NEW", "SEEN", "SEEN", "NEW", "SEEN"]
    assert "(2 times before)" in chooser.asked[3]           # the same words again, counted
    assert "answered 6 items (SEEN 3, NEW 3)" in run.log[-1] and "no item for" in run.log[-1]


def test_an_answer_it_is_not_sure_of_goes_back_to_the_model(monkeypatch):
    stream = Stream(["apple", "river", "meadow"])
    unsure = lambda state, labels: {"SEEN": 0.51, "NEW": 0.49} if "meadow" in state else seen_rule(state, labels)
    run, out = _run(Hands(stream, Chooser(unsure)), monkeypatch)
    assert out == STOP and stream.answers == ["NEW", "NEW"]
    assert "handed back" in run.log[-1] and "meadow" in run.log[-1] and "decide it yourself" in run.log[-1]


def test_no_answer_in_time_or_a_missing_control_goes_back_to_the_model(monkeypatch):
    run, out = _run(Hands(Stream(["apple"]), Chooser(lambda s, l: None)), monkeypatch)
    assert out == STOP and "gave no answer" in run.log[-1]
    run, out = _run(Hands(Stream(["apple"]), Chooser(seen_rule), controls=("SEEN",)), monkeypatch)
    assert out == STOP and "no control 'NEW'" in run.log[-1]


def test_a_stop_and_the_count_end_it(monkeypatch):
    stream = Stream(["w%d" % i for i in range(50)])
    run, out = _run(Hands(stream, Chooser(seen_rule), stop_after=3), monkeypatch)
    assert out == STOP and len(stream.answers) == 3
    stream = Stream(["w%d" % i for i in range(50)])
    run, out = _run(Hands(stream, Chooser(seen_rule)), monkeypatch, count=4)
    assert out == NEXT and len(stream.answers) == 4


def test_options_need_two_distinct_answers_and_may_name_their_controls():
    assert RC.options_of(Step({"options": ["Keep"]}, "react", "")) is None
    assert RC.options_of(Step({"options": ["Keep", "keep"]}, "react", "")) is None
    assert RC.options_of(Step({"options": {"yes": "Accept request", "no": "Decline"}}, "react", "")) == \
        {"yes": "Accept request", "no": "Decline"}


def test_without_a_local_model_it_says_so(monkeypatch):
    hands = Hands(Stream(["apple"]), None)
    run, out = _run(hands, monkeypatch)
    assert out == STOP and "no local decision model" in run.log[-1]
