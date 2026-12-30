"""How Nova is referred to (persona.pronouns): it goes with the voice until chosen, and every text takes it from
novakit/settings/chat.py."""
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from novakit import settings as S
from novakit.brain import brain
from novakit.settings import chat, speech
from novakit.setup import flow as sf
from novakit.ui import backend, panels, setup_api

SHE = re.compile(r"\b(she|her|hers|herself|girl|woman)\b", re.I)
WEB = Path(setup_api.__file__).parent / "web"


def test_pronouns_follow_the_voice_until_chosen_then_stay(tmp_path):
    settings = S.Settings(tmp_path / "settings.json")
    for voice in speech.VOICES:
        settings.update({"voice.name": voice})
        assert chat.pronouns(settings.get()) == ("she" if speech.voice_range(voice) == "high" else "he")
    settings.update({"persona.pronouns": "they"})
    for voice in ("javert", "fantine"):
        settings.update({"voice.name": voice})
        assert chat.pronouns(S.Settings(tmp_path / "settings.json").get()) == "they"
    said = S.run_settings_tool("update_settings", {"changes": [{"key": "persona.pronouns", "value": "He"}]}, settings)
    assert said.startswith("Changed") and chat.pronouns(settings.get()) == "he"


def test_the_default_personality_changes_only_its_words():
    she, he, they = (chat.default_style(p) for p in ("she", "he", "they"))
    assert she == chat.DEFAULT_STYLE and she.startswith("Nova is a girl, and she owns it")
    assert he == (she.replace("a girl", "a guy").replace("young woman", "young man").replace(" she ", " he ")
                  .replace("She ", "He ").replace("has her own", "has his own").replace("in her own", "in his own"))
    assert they.startswith("Nova is a person, and they own it") and "They have real feelings" in they
    assert not SHE.search(he) and not SHE.search(they)


@pytest.mark.parametrize("own", ["Nova is dry, brief and a little grumpy.", "She is a pirate captain."])
def test_a_personality_the_user_wrote_is_never_changed(tmp_path, own):
    settings = S.Settings(tmp_path / "settings.json")
    settings.update({"chat.style": own, "voice.name": "javert", "persona.pronouns": "they"})
    assert chat.personality(settings.get()) == own and settings.get()["chat"]["style"] == own
    assert own in brain.Brain._who_you_are(SimpleNamespace(settings=settings))


@pytest.mark.parametrize("which", ["he", "they"])
def test_nothing_says_she_once_they_chose_otherwise(tmp_path, which):
    settings = S.Settings(tmp_path / "settings.json")
    settings.update({"persona.pronouns": which, "voice.name": "fantine"})
    told = brain.Brain._who_you_are(SimpleNamespace(settings=settings))
    assert not SHE.search(told) and f"Your pronouns: {which}," in told
    view = panels.prefs_schema(settings.get())
    text = [(i["label"], i["help"], i["value"] if i["key"] == "chat.style" else "") for g in view["groups"] for i in g["items"]]
    assert not SHE.search(json.dumps(text) + json.dumps([(g["title"], g["about"]) for g in view["groups"]]))
    su = setup_api.Setup(backend.Backend(None, None, None, settings, data_dir_path=tmp_path),
                         keystore=(lambda v, k: True, lambda v: False), nova=lambda cmd: {"ok": False}, items=[])
    for step in sf.STEPS:
        su.store().update(step=step, consent=True, choices={"provider": "anthropic", "model": "claude-haiku-5-5"})
        shown = su.view()
        shown.get("look", {}).pop("pronoun_choices", None)                      # the chooser names all three
        shown.get("look", {}).pop("pronouns", None)
        for voice in shown.get("look", {}).get("voices", ()):
            voice.pop("pronouns")
        assert not SHE.search(json.dumps(shown)), step
    for page in ("setup.html", "setup.js"):
        lines = (WEB / page).read_text().splitlines()
        assert not [line for line in lines if not line.lstrip().startswith("//") and SHE.search(line)], page


def test_setup_keeps_pronouns_on_auto_unless_one_is_picked(tmp_path):
    settings = S.Settings(tmp_path / "settings.json")
    su = setup_api.Setup(backend.Backend(None, None, None, settings, data_dir_path=tmp_path),
                         keystore=(lambda v, k: True, lambda v: False), nova=lambda cmd: {"ok": False}, items=[])
    for look, kept in (({"voice": "javert"}, "auto"), ({"pronouns": "she"}, "she")):
        su.store().update(step="look", consent=True, choices={"provider": "anthropic"})
        su.act({"action": "next", "look": look})
        assert settings.get()["persona"]["pronouns"] == kept
