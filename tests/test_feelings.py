"""The mascot's face while Nova talks: the model picks a feeling per line, and the face changes calmly."""
import threading

from novakit.voice.speak import feeling


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class Answer:
    def __init__(self, probs):
        self.probs = probs

    def wait(self, timeout=1.0):
        return {"feel": self.probs}


class Decider:
    """Answers each line with the probabilities given for it; remembers what it was asked."""

    def __init__(self, answers):
        self.answers, self.asked = answers, []

    def ask_choice(self, state, questions, prio=None):
        self.asked.append((state, questions, prio))
        line = state.rsplit('Nova says: "', 1)[1][:-1]
        return Answer(self.answers[line])


def option(name):
    return next(k for k, v in feeling.OPTIONS.items() if v == name)


def make(answers, enabled=True):
    shown, clock = [], Clock()
    f = feeling.Feelings(Decider(answers), shown.append, enabled=lambda: enabled, asked=lambda: "my cat died",
                         prio=1, clock=clock)
    return f, shown, clock


def sure(name, p=0.9):
    return {**{k: (1 - p) / 8 for k in feeling.OPTIONS}, option(name): p}


def test_the_model_reads_the_line_in_its_place_and_the_face_follows():
    f, shown, _ = make({"I am so sorry to hear that.": sure("sad")})
    f.ask("I am so sorry to hear that.")
    state, questions, prio = f.decider.asked[0]
    assert '"my cat died"' in state and list(questions["feel"][1]) == list(feeling.OPTIONS) and prio == 1
    assert f.feel(feeling.pick(Answer(sure("sad")).wait())) and shown == ["sad"]


def test_a_plain_or_unsure_line_keeps_the_face_it_has():
    f, shown, clock = make({})
    f.feel("happy")
    clock.t += 10
    assert not f.feel(feeling.pick(Answer(sure("", 0.9)).wait()))          # plain
    assert not f.feel(feeling.pick(Answer(sure("sad", 0.3)).wait()))       # not sure
    assert shown == ["happy"]


def test_a_new_feeling_waits_until_the_last_one_had_its_time():
    f, shown, clock = make({})
    f.feel("happy")
    clock.t += 1.0
    assert not f.feel("surprised")
    clock.t += feeling.HOLD_S
    assert f.feel("surprised") and shown == ["happy", "surprised"]


def test_the_end_of_the_turn_brings_the_plain_face_back_once():
    f, shown, _ = make({})
    f.feel("loving")
    f.clear()
    f.clear()
    assert shown == ["loving", ""]
    assert f.feel("happy")                    # the next turn starts fresh, no hold left over


def test_switched_off_nothing_is_asked():
    f, shown, _ = make({"Done.": sure("proud")}, enabled=False)
    f.ask("Done.")
    f.show("Done.", 0.0)
    assert f.decider.asked == [] and shown == []


def test_the_face_changes_when_the_line_starts_to_play():
    shown, done = [], threading.Event()
    f = feeling.Feelings(Decider({"Ha, that is a good one.": sure("laughing")}),
                         lambda n: (shown.append(n), done.set()))
    f.ask("Ha, that is a good one.")
    f.show("Ha, that is a good one.", 0.2)
    assert not done.wait(0.1) and done.wait(1.0) and shown == ["laughing"]


def test_a_broken_setting_or_model_never_stops_the_voice():
    def broken():
        raise RuntimeError("settings unreadable")
    f = feeling.Feelings(Decider({}), [].append, enabled=broken)
    f.ask("Hello.")                                         # does not raise
    f.show("Hello.", 0.0)
