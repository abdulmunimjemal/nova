"""The prompt tells the model what Nova runs on, so it never guesses another model's name."""
from types import SimpleNamespace

from novakit.brain import brain as brain_mod


def _brain(vendor, model_setting, args_model="claude-opus-5-5"):
    b = brain_mod.Brain.__new__(brain_mod.Brain)
    b.keys = SimpleNamespace(vendor=vendor)
    b.args = SimpleNamespace(model=args_model)
    b.settings = SimpleNamespace(get=lambda: {"provider": {"name": vendor, "model": model_setting}})
    b.nova = SimpleNamespace(ears=SimpleNamespace(name="parakeet-v2"), voice_name=lambda: "alba")
    return b


def test_openrouter_model_and_voice_are_named():
    line = _brain("openrouter", "google/gemini-3.1-flash-lite")._about_self()
    assert "google/gemini-3.1-flash-lite" in line and "OpenRouter" in line
    assert "parakeet-v2" in line and "alba" in line


def test_anthropic_uses_the_running_model():
    assert "claude-opus-5-5" in _brain("anthropic", "", "claude-opus-5-5")._about_self()


def test_never_breaks_the_prompt():
    b = brain_mod.Brain.__new__(brain_mod.Brain)
    assert b._about_self() == ""


def test_hands_read_coordinates_for_the_model_really_in_use():
    from novakit.hands import wire, actgrammar
    b = _brain("openrouter", "google/gemini-3.1-flash-lite")
    assert wire._model_name(b) == "google/gemini-3.1-flash-lite"
    assert actgrammar.coordinate_space("auto", wire._model_name(b)) == actgrammar.NORM1000
    assert wire._model_name(_brain("anthropic", "", "claude-haiku-5-5")) == "claude-haiku-5-5"
    assert actgrammar.coordinate_space("auto", "anthropic/claude-haiku-5.5") == actgrammar.PIXELS
