"""Key, credit and offline errors at runtime, said once with the fix (novakit/brain/providers/runtime_errors.py): the brain,
the decision model, the cloud voice and Live. No network, no keys."""
import json
import queue
import threading
from types import SimpleNamespace

import anthropic
import pytest

from novakit.brain.decide import decide
from novakit.brain import providers
from novakit.brain.providers import chat_completions, keydoctor as kd, keys, responses, runtime_errors as rt, wire
from novakit.brain.providers.http import ProviderError
from novakit.brain import brain as nova_brain  # noqa: E402


def req(**kw):
    r = {"system": "You are Nova.", "messages": [{"role": "user", "content": [{"type": "text", "text": "hi"}]}],
         "tools": [], "max_tokens": 50, "tool_choice": None, "effort": None, "temperature": None}
    r.update(kw)
    return r


def scripted_sse(monkeypatch, script, seen):
    """Each request takes the next item of `script`: an exception to raise, or a list of events."""
    def sse(url, **kw):
        seen.append(kw["payload"])
        step = script.pop(0)
        if isinstance(step, Exception):
            raise step
        yield from step
    monkeypatch.setattr(chat_completions, "sse_json", sse)
    monkeypatch.setattr(responses, "sse_json", sse)


OK_EVENTS = [{"choices": [{"delta": {"content": "Hello."}, "finish_reason": "stop"}]}]


# ------------------------------------------------------------------ diagnosing runtime errors
def sdk(status, text):
    return wire.to_sdk_error(ProviderError(f"HTTP {status} from api.example: {text}", status))


@pytest.mark.parametrize("vendor,exc,code,words", [
    ("openrouter", sdk(401, "No auth credentials found"), kd.BAD_KEY,
     "My OpenRouter key was refused. Open Settings to fix it"),
    ("openrouter", sdk(402, "Insufficient credits"), kd.NO_CREDIT,
     "Your OpenRouter account is out of credit. Add credit at openrouter.ai/settings/credits"),
    ("openai", sdk(429, "You exceeded your current quota (insufficient_quota)"), kd.NO_CREDIT,
     "Your OpenAI account is out of credit. Add credit at platform.openai.com/settings/organization/billing"),
    ("gemini", sdk(400, "Precondition check failed: billing is not enabled (FAILED_PRECONDITION)"), kd.NO_CREDIT,
     "Your Google Gemini account is out of credit"),
    ("openai", sdk(429, "Rate limit reached for requests"), kd.RATE_LIMIT, "limiting how fast"),
    ("anthropic", anthropic.APIConnectionError(message="Connection error.", request=None), kd.OFFLINE,
     "I'm offline. I'll answer when the connection is back"),
    ("openrouter", sdk(503, "overloaded"), kd.DOWN, "having trouble"),
])
def test_runtime_errors_become_one_sentence_with_the_fix(vendor, exc, code, words):
    d = rt.diagnose(vendor, exc)
    assert d.code == code and words in rt.sentence(d)
    assert not rt.sentence(d).endswith(".")          # nova.problem adds the period when it speaks


def test_not_account_problems_stay_unnamed():
    assert rt.diagnose("openrouter", sdk(400, "tool schema invalid")) is None
    assert rt.diagnose("openai-compatible", wire.MissingKey("openai-compatible", "OPENAI_COMPATIBLE_API_KEY", "your server")) is None
    timeout = anthropic.APITimeoutError(request=None)
    assert rt.diagnose("anthropic", timeout) is None          # slow, not offline


def test_hold_ten_minutes_lifts_on_a_new_key_and_says_once():
    t = {"now": 0.0}
    key = {"h": "a"}
    tr = rt.Tracker(clock=lambda: t["now"], key_hash=lambda v: key["h"])
    d = kd.explain("openrouter", kd.NO_CREDIT)
    tr.failed("openrouter", d)
    assert tr.blocked("openrouter") is d
    t["now"] = 599
    assert tr.blocked("openrouter") is d
    t["now"] = 601
    assert tr.blocked("openrouter") is None
    tr.failed("openrouter", d)
    key["h"] = "b"                                     # saved a new key in Settings
    assert tr.blocked("openrouter") is None
    tr.failed("openrouter", kd.explain("openrouter", kd.RATE_LIMIT))
    assert tr.blocked("openrouter") is None            # a rate limit passes by itself: no hold
    assert tr.say_once("x") and not tr.say_once("x")
    t["now"] = 2000
    assert tr.say_once("x")


# ------------------------------------------------------------------ the brain, end to end with fake streams
class FakeNovaProblems:
    def __init__(self):
        self.calls = []

    def problem(self, key, msg, speak=False):
        self.calls.append((key, msg, speak))


def brain_on(monkeypatch, script, vendor="openrouter"):
    seen = []
    scripted_sse(monkeypatch, script, seen)
    monkeypatch.setattr(keys, "api_key", lambda v: "sk-test-key")
    client = providers.get_client(vendor, "x/y")
    b = nova_brain.Brain.__new__(nova_brain.Brain)
    b.keys = SimpleNamespace(entries=[(vendor, client)], client=client, label=vendor, rotate=lambda: None,
                             vendor=vendor)
    b.request_kwargs = lambda: dict(model="m", max_tokens=20, messages=[{"role": "user", "content": "hi"}])
    b.drop_web_search = lambda e: False
    b.nova = None
    return b, seen


def run_turn(b):
    out, result = queue.Queue(), {}
    b._stream(out, result, threading.Event())
    said = []
    while (s := out.get(timeout=2)) is not None:
        said.append(s)
    return said, result


def test_brain_402_says_the_credit_fix_and_holds_the_provider(monkeypatch):
    b, seen = brain_on(monkeypatch, [ProviderError("HTTP 402 from openrouter.ai: Insufficient credits", 402)])
    said, result = run_turn(b)
    assert said == [] and result["problem"].startswith("Your OpenRouter account is out of credit")
    said2, result2 = run_turn(b)                       # the next utterance: no request at all
    assert len(seen) == 1 and said2 == [] and result2["problem"] == result["problem"]


def test_brain_openai_quota_is_not_called_a_rate_limit(monkeypatch):
    b, _ = brain_on(monkeypatch, [ProviderError(
        "HTTP 429 from api.openai.com: You exceeded your current quota. (insufficient_quota)", 429)], "openai")
    said, result = run_turn(b)
    assert said == [] and "out of credit" in result["problem"] and "rate limited" not in json.dumps(said)


def test_brain_offline_is_said_once(monkeypatch):
    b, _ = brain_on(monkeypatch, [ProviderError("could not reach openrouter.ai: ConnectionError", None)] * 2)
    _, r1 = run_turn(b)
    _, r2 = run_turn(b)
    assert r1["problem"] == r2["problem"] == "I'm offline. I'll answer when the connection is back"
    assert rt.TRACKER.blocked("openrouter") is None          # offline is not held: the next turn tries again
    assert rt.TRACKER.say_once(r1["problem"]) is True         # nothing said yet: the turn says it via problem()
    assert rt.TRACKER.say_once(r1["problem"]) is False


def test_nova_turn_speaks_the_problem_once(monkeypatch):
    """The turn hands result["problem"] to nova.problem with speak=True once, then speak=False."""
    nova = FakeNovaProblems()
    text = "My OpenRouter key was refused. Open Settings to fix it"
    for _ in range(3):
        nova.problem("brain", text, speak=rt.TRACKER.say_once(text))
    assert [c[2] for c in nova.calls] == [True, False, False]


# ------------------------------------------------------------------ the decision, the cloud voice, Live
def test_decision_key_problem_is_named_once_and_held(monkeypatch):
    from novakit.brain.decide import heard_gate as hg
    monkeypatch.setattr(hg, "GATE", hg.Gate())
    calls = []

    class Messages:
        def create(self, **kw):
            calls.append(kw)
            raise sdk(401, "Invalid API key")
    problems = FakeNovaProblems()
    d = decide.FastDecider(lambda: SimpleNamespace(messages=Messages()), lambda: "x/y", vendor_fn=lambda: "openrouter")

    class St:
        def get(self):
            return {"speech": {"decide": "model"}}
    problems.brain = SimpleNamespace(settings=St(), session_id=None, decider=d)
    problems.recent_said, problems._said_at = [], 0.0
    for _ in range(3):
        hg.check(problems, "open my mail", True, log=lambda *_: None)
    assert len(calls) == 1                              # held after the first refusal
    assert problems.calls[0] == ("decide", "My OpenRouter key was refused. Open Settings to fix it", True)
    assert all(not c[2] for c in problems.calls[1:])


def test_cloud_voice_quota_rests_ten_minutes_with_the_fix():
    from novakit.voice.speak import cloud as cv
    clock = {"t": 0.0}
    err = cv.CloudVoiceError("HTTP 429", 429, '{"error": {"code": "insufficient_quota"}}')

    def post(url, key, body, timeout):
        raise err
    v = cv.CloudVoice(cv.Keys(lookup=lambda vend: "k"), post, clock=lambda: clock["t"])
    st = SimpleNamespace(get=lambda: {"voice": {"engine": "openai"}})
    problems = FakeNovaProblems()
    problems._settings = lambda: st
    problems._clips_busy = True
    problems._clips_for = v.pick(cv.config(st)).ident
    assert list(cv.speak(problems, "hi", v)) == []
    assert v.down_until == cv.AUTH_RETRY_S
    assert problems.calls[-1][1].startswith("Your OpenAI account is out of credit. Add credit at "
                                            "platform.openai.com/settings/organization/billing")


def test_live_start_error_is_not_cut_to_40_characters(monkeypatch):
    from novakit.voice import live
    problems = FakeNovaProblems()

    class St:
        def get(self):
            return {"live": {"provider": "gemini"}}
    problems.brain = SimpleNamespace(settings=St(), sleep_requested=False)
    long = "The live provider setting is not usable because the base URL must be an https address"
    monkeypatch.setattr(live, "make_backend", lambda cfg: (_ for _ in ()).throw(ValueError(long)))
    live.run(problems, log=lambda *_: None)
    assert long in problems.calls[-1][1]


def test_live_refused_key_names_the_fix_and_holds(monkeypatch):
    from novakit.voice import live
    problems = FakeNovaProblems()

    class St:
        def get(self):
            return {"live": {"provider": "gemini"}}
    problems.brain = SimpleNamespace(settings=St(), sleep_requested=False)
    made = []

    def make(cfg):
        made.append(1)
        raise ProviderError("Gemini Live WebSocket closed by the server: API key not valid. Please pass a valid "
                            "API key.")
    monkeypatch.setattr(live, "make_backend", make)
    live.run(problems, log=lambda *_: None)
    r = live.run(problems, log=lambda *_: None)
    assert problems.calls[0] == ("live", "My Google Gemini key was refused. Open Settings to fix it", True)
    assert len(made) == 1 and r == "could not start: bad_key"


# ------------------------------------------------------------------ the Retry button, any provider
def test_retry_uses_the_free_key_check_on_openrouter(monkeypatch):
    monkeypatch.setattr(keys, "api_key", lambda v: "sk-or-test")
    rt.TRACKER.failed("openrouter", kd.explain("openrouter", kd.BAD_KEY))
    checked = []

    def good(vendor, key):
        checked.append(vendor)
        return kd.explain(vendor, kd.OK)
    assert rt.recheck("openrouter", object(), diagnose_key=good) is None
    assert checked == ["openrouter"] and rt.TRACKER.blocked("openrouter") is None
    empty = rt.recheck("openrouter", object(), diagnose_key=lambda v, k: kd.explain(v, kd.NO_CREDIT))
    assert empty.startswith("Your OpenRouter account is out of credit")
    assert rt.TRACKER.blocked("openrouter").code == kd.NO_CREDIT


def test_retry_on_a_local_server_sends_one_tiny_request(monkeypatch):
    calls = []

    class Messages:
        def create(self, **kw):
            calls.append(kw)
            raise anthropic.APIConnectionError(message="Connection error.", request=None)
    client = SimpleNamespace(messages=Messages())
    assert rt.recheck("openai-compatible", client) == "I'm offline. I'll answer when the connection is back"
    assert calls[0]["max_tokens"] == 1


def test_retry_names_a_missing_key(monkeypatch):
    monkeypatch.setattr(keys, "api_key", lambda v: None)
    assert "No key for OpenRouter" in rt.recheck("openrouter", object())
