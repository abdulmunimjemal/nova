"""How much the email checks tell, and that the engine's own log lines reach Nova's log."""
import logging

from novakit.assistant import proactive as p
from novakit.core import log as log_mod
from novakit.settings import _validate


class _S:
    def __init__(self, d):
        self.d = d

    def get(self):
        return self.d


def test_style_is_read_and_defaults_to_balanced():
    assert p.read_config(_S({})).check_style == "balanced"
    assert p.read_config(_S({"checks": {"style": "eager"}})).check_style == "eager"
    assert p.read_config(_S({"checks": {"style": "nonsense"}})).check_style == "balanced"


def test_style_can_be_said_in_plain_words():
    assert _validate("checks.style", "more") == ("eager", None)
    assert _validate("checks.style", "less") == ("quiet", None)
    assert _validate("checks.style", "loud")[0] is None


def _notice(**ctx):
    return {"kind": "update", "urgency": "normal", "spoken": "Sara asked to move Monday's call.",
            "context": {"user_active": True, **ctx}}


def test_check_updates_are_spoken_only_at_the_mac_and_never_in_calls_or_at_night():
    assert p.suggest_channel(_notice(speak_updates=True)) == "speak"
    assert p.suggest_channel(_notice(speak_updates=False)) == "notify"          # style quiet
    assert p.suggest_channel(_notice(speak_updates=True, in_meeting=True)) == "notify"
    assert p.suggest_channel(_notice(speak_updates=True, quiet_hours=True)) == "notify"
    n = _notice(speak_updates=True)
    n["context"]["user_active"] = False
    assert p.suggest_channel(n) == "notify"


def test_engine_log_lines_reach_novas_log(capsys):
    log_mod.route_module_logs()
    logging.getLogger("nova.proactive").info("check: %d new", 3)
    assert "(proactive: check: 3 new)" in capsys.readouterr().out


def test_prompt_says_the_request_is_the_go_ahead():
    from novakit.brain import prompts
    text = " ".join(str(getattr(prompts, n)) for n in dir(prompts) if n.isupper() and isinstance(getattr(prompts, n), str))
    assert "request is the go-ahead" in text and "Never ask \"shall I\"" in text
