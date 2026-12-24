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

