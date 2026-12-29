"""triage(): the local questions about an utterance are queued at once in the order the turn reads them, and the turn
takes the same questions back instead of asking again. Fakes only: no model, no microphone."""
from types import SimpleNamespace

from novakit.app.conversation import ConversationMixin


class Decider:
    def __init__(self):
        self.queued = []

    def config(self):
        return {"intent": "live"}

    def ask(self, text, ctx, where):
        self.queued.append("intent")
        return SimpleNamespace(text=text, ctx=ctx)


def nova(asked=""):
    n = SimpleNamespace(decider=Decider(), _asked_line=lambda: asked, listening_active=lambda: False,
                        _settings=lambda: SimpleNamespace(get=lambda: {"speech": {"decide_awake": "first"}}))
    n.ask_order = lambda t, during=False: n.decider.queued.append("order")
    n.ask_road = lambda t: n.decider.queued.append("road")
    n.ask_step = lambda t: n.decider.queued.append("step")
    n._intent_ask = lambda *a, **k: ConversationMixin._intent_ask(n, *a, **k)
    return n


def test_the_questions_are_queued_in_the_order_the_turn_reads_them():
    n = nova()
    ConversationMixin.triage(n, "what about tomorrow", awake=True)
    assert n.decider.queued == ["order", "intent", "step", "road"]


def test_the_turn_takes_the_same_intent_question_back_once():
    n = nova()
    ConversationMixin.triage(n, "what about tomorrow", awake=True)
    early = n._intent_early[1]
    got, _ = ConversationMixin._intent_ask(n, "What about  tomorrow", "heard", awake=True, asked="")
    assert got is early and n.decider.queued.count("intent") == 1
    again, _ = ConversationMixin._intent_ask(n, "what about tomorrow", "heard", awake=True, asked="")
    assert again is not early                               # used once: a second turn asks afresh


def test_other_words_or_another_state_are_asked_afresh():
    n = nova()
    ConversationMixin.triage(n, "what about tomorrow", awake=True)
    got, _ = ConversationMixin._intent_ask(n, "what about friday", "heard", awake=True, asked="")
    assert got.text == "what about friday"
    ConversationMixin.triage(n, "what about tomorrow", awake=True)
    got, _ = ConversationMixin._intent_ask(n, "what about tomorrow", "heard", awake=True, asked="Shall I send it?")
    assert "Shall I send it?" in got.ctx and n.decider.queued.count("intent") == 4


def test_the_intent_is_not_asked_early_when_the_turn_would_not_wait_for_it():
    n = nova(asked="Shall I send it?")                     # an answer to Nova's question passes without it
    ConversationMixin.triage(n, "yes please", awake=True)
    n2 = nova()
    n2._settings = lambda: SimpleNamespace(get=lambda: {"speech": {"decide_awake": "after"}})   # no check while awake
    ConversationMixin.triage(n2, "what about tomorrow", awake=True)
    assert "intent" not in n.decider.queued + n2.decider.queued


def test_words_with_the_name_or_said_while_asleep_skip_the_idle_talk_question():
    n = nova()
    ConversationMixin.triage(n, "open safari", awake=False)
    ConversationMixin.triage(n, "Hey Nova, open Safari", awake=True)
    assert "intent" not in n.decider.queued
