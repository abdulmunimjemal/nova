"""The router's reading of the model's reply: named actions expand to their steps, and anything unknown or unsafe
goes to the main model. A fake client only; nothing is run."""
import json

import pytest

from novakit.brain.decide import router
from novakit.hands import app_tips


@pytest.fixture(autouse=True)
def skill(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVA_DATA_DIR", str(tmp_path))
    (tmp_path / "skills" / "calls").mkdir(parents=True)
    (tmp_path / "skills" / "calls" / "SKILL.md").write_text("""---
name: calls
description: d
metadata:
  sites: [meet.google.com]
---
```actions
- {name: mute, when: toggle the microphone, steps: [{do: key, keys: cmd+d}]}
- {name: find, when: find words, text: true, steps: [{do: key, keys: cmd+f}, {do: type, text: "{text}"}]}
```
""")


def route(reply):
    def create(**kw):
        if isinstance(reply, Exception):
            raise reply
        text = reply if isinstance(reply, str) else json.dumps(reply)
        return type("R", (), {"content": [type("B", (), {"text": text})()]})()
    client = type("C", (), {"messages": type("M", (), {"create": staticmethod(create)})()})()
    r = router.Router(lambda: client, lambda: "fast", vendor_fn=lambda: "openrouter")
    return r.route("x", "Google Chrome", "w1 button Leave", app_tips.actions_for("Google Chrome", "https://meet.google.com/x"))


def test_named_actions_expand_and_fill_text():
    assert route({"route": "act", "steps": [{"action": "mute"}], "say": "Muted"})["steps"] == [{"do": "key", "keys": "cmd+d"}]
    r = route({"route": "act", "steps": [{"action": "find", "text": "budget"}], "say": "Found"})
    assert {"do": "type", "text": "budget"} in r["steps"]


def test_generic_steps_keep_only_their_known_fields():
    assert route({"route": "act", "steps": [{"do": "click", "id": "w1", "x": 5}], "say": "ok"})["steps"] == [{"do": "click", "id": "w1"}]


@pytest.mark.parametrize("reply", [{"route": "act", "steps": [{"action": "launch-rockets"}]},
                                   {"route": "act", "steps": [{"do": "run_shell", "cmd": "rm"}]},
                                   {"route": "act", "steps": [{"action": "find"}]}, "not json", TimeoutError()])
def test_anything_unknown_or_unsafe_goes_to_the_model(reply):
    assert route(reply)["route"] == "model"
