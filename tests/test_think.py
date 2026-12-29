"""think_hard and the smart model setting (no model is called)."""
from novakit.brain import think


class Client:
    def __init__(self):
        self.messages, self.kw = self, None

    def create(self, **kw):
        self.kw = kw
        return type("R", (), {"content": [type("B", (), {"text": "78"})()]})()


def test_think_hard_uses_the_smart_model_mapped_for_openrouter():
    c = Client()
    brain = type("B", (), {"keys": type("K", (), {"vendor": "openrouter", "client": c})(),
                           "settings": type("S", (), {"get": lambda self: {}})()})()
    out = think.think_hard(brain, {"question": "weekdays?", "context": "2027"})
    assert c.kw["model"] == "anthropic/claude-opus-5.5" and "78" in out



def _brain(vendor, smart="", talking="claude-haiku-5-5", client=None):
    cfg = {"smart_model": {"model": smart}} if smart else {}
    return type("B", (), {"keys": type("K", (), {"vendor": vendor, "client": client})(),
                          "settings": type("S", (), {"get": lambda self: cfg})(),
                          "model_in_use": lambda self: talking})()


def test_a_hard_request_moves_only_to_a_model_the_provider_has_and_that_is_not_already_talking():
    assert think.stronger_model(_brain("anthropic")) == think.SMART_MODEL
    assert think.stronger_model(_brain("anthropic", talking=think.SMART_MODEL)) == ""
    assert think.stronger_model(_brain("gemini")) == ""                     # the default name is not on this provider
    assert think.stronger_model(_brain("gemini", smart="gemini-pro-3")) == "gemini-pro-3"


def test_a_failed_smart_model_never_breaks_the_turn():
    class Down:
        messages = property(lambda self: self)

        def create(self, **kw):
            raise TimeoutError

    out = think.think_hard(_brain("anthropic", client=Down()), {"question": "plan my week"})
    assert "could not answer" in out and think.think_hard(_brain("anthropic"), {"question": " "}) == "Give the question."
