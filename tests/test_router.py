"""The router: three roads (act, model, think), named actions from the user's app skills, and every doubt goes to the
model. A fake client only; nothing is run."""
import json

import pytest

from novakit.brain.decide import router
from novakit.hands import app_tips


@pytest.fixture(autouse=True)
def skill(monkeypatch, tmp_path):
    monkeypatch.setenv("NOVA_DATA_DIR", str(tmp_path))
    d = tmp_path / "skills" / "calls"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text("""---
name: calls
description: d
metadata:
  apps: [my app]
  sites: [meet.google.com]
---
Know-how.

```actions
- {name: mute, when: turn my microphone on or off, steps: [{do: key, keys: cmd+d}]}
- {name: find, when: find words, text: true, steps: [{do: key, keys: cmd+f}, {do: type, text: "{text}"}]}
- {name: menu, when: run a menu command, text: true, steps: [{do: menu_pick, path: "{text}"}]}
```
""")


class Client:
    def __init__(self, reply):
        self.reply, self.messages, self.kw = reply, self, None

    def create(self, **kw):
        self.kw = kw
        if isinstance(self.reply, Exception):
            raise self.reply
        text = self.reply if isinstance(self.reply, str) else json.dumps(self.reply)
        return type("R", (), {"content": [type("B", (), {"text": text})()]})()


def _route(reply, text="mute me", app="Google Chrome", view="w1 button Leave call", where="https://meet.google.com/x"):
    c = Client(reply)
    r = router.Router(lambda: c, lambda: "fast-model", vendor_fn=lambda: "openrouter")
    return r.route(text, app, view, app_tips.actions_for(app, where)), c


def test_a_named_action_expands_to_its_steps():
    r, c = _route({"route": "act", "steps": [{"action": "mute"}], "say": "Muted"})
    assert r["route"] == "act" and r["steps"] == [{"do": "key", "keys": "cmd+d"}] and r["say"] == "Muted"
    assert "- mute: turn my microphone on or off" in c.kw["messages"][0]["content"]


def test_an_action_that_takes_text_fills_it_in():
    r, _ = _route({"route": "act", "steps": [{"action": "find", "text": "freeze row 1"}], "say": "Found"})
    assert {"do": "type", "text": "freeze row 1"} in r["steps"]


def test_unknown_or_bad_steps_go_to_the_model():
    assert _route({"route": "act", "steps": [{"action": "launch-rockets"}]})[0]["route"] == "model"
    assert _route({"route": "act", "steps": [{"do": "run_shell", "cmd": "rm"}]})[0]["route"] == "model"
    assert _route({"route": "act", "steps": [{"action": "menu"}]})[0]["route"] == "model"
    assert _route("not json")[0]["route"] == "model"
    assert _route(TimeoutError())[0]["route"] == "model"


def test_think_road():
    assert _route({"route": "think"}, text="should I rent or buy, think hard")[0]["route"] == "think"


def test_generic_clicks_pass_through():
    r, _ = _route({"route": "act", "steps": [{"do": "click", "id": "w1", "x": 5}], "say": "Left the call"})
    assert r["steps"] == [{"do": "click", "id": "w1"}]


def test_menu_actions_fill_the_path():
    acts = app_tips.actions_for("My App")
    steps = router.expand([{"action": "menu", "text": "Format > Cells"}], acts)
    assert steps == [{"do": "menu_pick", "path": "Format > Cells"}]


def test_shortcuts_and_menus_need_no_skill():
    r, _ = _route({"route": "act", "steps": [{"do": "key", "keys": "cmd+z"}], "say": "Undone"}, app="Any", where="")
    assert r["route"] == "act" and r["steps"] == [{"do": "key", "keys": "cmd+z"}]
    assert router.expand([{"do": "menu_pick", "path": "Insert > Rows"}], []) == [{"do": "menu_pick", "path": "Insert > Rows"}]
