"""The local decider's worker: loading the configured model on its own thread, staying usable when the model is
missing or broken, unloading when nothing asks it, candidate pruning, its log report, and its settings by voice. A
fake backend only: no MLX model is loaded, nothing is clicked and no live Mac state is read."""
from novakit.brain.decide import local
from novakit.brain.decide import shadow
from novakit.settings import Settings, run_settings_tool
from novakit.settings import decider as decider_settings


class FakeBackend:
    """A plain language model: characters as tokens; a cache is the list of tokens read so far. Every label is
    equally likely unless a subclass says otherwise."""
    instances: list = []

    def __init__(self, name):
        self.name = name
        self.fed: list[str] = []
        self.ids = {}
        FakeBackend.instances.append(self)

    def chat_parts(self, system):
        return "<sys>" + system + "</sys><user>", "</user><assistant>"

    def encode(self, text):
        return [ord(c) for c in text]

    def single_token(self, text):
        if len(text.strip()) == 1 or text.strip() in ("yes", "no"):
            return self.ids.setdefault(text, 100000 + len(self.ids))
        return None

    def new_cache(self):
        return []

    def copy(self, cache):
        return list(cache)

    def feed(self, tokens, cache):
        self.fed.append("".join(chr(t) for t in tokens))
        cache.extend(tokens)

    def logits(self, tokens, cache, ids):
        cache.extend(tokens)
        return [0.0 for _ in ids]

    def end_odds(self, tokens, cache, ends):
        return 0.5

    def close(self):
        pass


def make(tmp_path, factory=FakeBackend, **cfg):
    c = {"decider": {"model": "test/fake-model", "intent": "live", **cfg}}
    return local.LocalDecider(c, backend_factory=factory, log_path=tmp_path / "shadow.jsonl")


def test_prune_keeps_the_match_and_reading_order():
    lines = [f"e{i} Button 'Item {i}'" for i in range(1, 80)] + ["e99 Button 'Archive'"]
    kept = local.prune("click archive", local.candidates("\n".join(lines)), 40)
    assert len(kept) == 40 and any(c["id"] == "e99" for c in kept)
    order = [int(c["id"][1:]) for c in kept]
    assert order == sorted(order)


def test_missing_mlx_is_unavailable_and_not_tried_every_turn(tmp_path):
    calls = []

    def missing(name):
        calls.append(name)
        raise ImportError("No module named 'mlx_lm'", name="mlx_lm")
    d = make(tmp_path, factory=missing)
    for _ in range(2):
        assert d.intent("stop", timeout=10)["status"].startswith("unavailable")
    assert d.status.startswith("unavailable") and len(calls) == 1


def test_missing_weights_are_unavailable(tmp_path):
    def missing(name):
        raise FileNotFoundError("test/fake-model is not downloaded")
    assert make(tmp_path, factory=missing).intent("stop", timeout=10)["status"].startswith("unavailable")


def test_a_failing_model_never_stops_the_worker(tmp_path):
    class Broken(FakeBackend):
        def logits(self, *a):
            raise RuntimeError("metal")
    d = make(tmp_path, factory=Broken)
    assert d.intent("stop", timeout=10)["status"].startswith("error")
    assert d.intent("stop", timeout=10)["status"].startswith("error") and d.wait_idle(10)


def test_nothing_asks_it_when_everything_is_off(tmp_path):
    d = make(tmp_path, intent="off", steps="off")
    assert not d.enabled() and d.ask("stop") is None and d.ask_road("open mail") is None
    assert d._thread is None and not (tmp_path / "shadow.jsonl").exists()


def test_switching_off_unloads_the_model(tmp_path):
    cfg = {"decider": {"model": "test/fake-model", "intent": "live"}}
    d = local.LocalDecider(cfg, backend_factory=FakeBackend, log_path=tmp_path / "s.jsonl")
    d.intent("stop", timeout=10)
    assert d.backend is not None
    cfg["decider"]["intent"] = "off"                  # the steps still use the model: kept
    d.ask("stop")
    assert d.wait_idle(10) and d.backend is not None
    cfg["decider"]["steps"] = "off"                   # nothing uses it now: unloaded
    d.ask("stop")
    assert d.wait_idle(10) and d.backend is None


def test_a_new_model_setting_loads_that_model(tmp_path):
    cfg = {"decider": {"model": "test/one", "intent": "live"}}
    d = local.LocalDecider(cfg, backend_factory=FakeBackend, log_path=tmp_path / "s.jsonl")
    assert d.intent("stop", timeout=10)["model"] == "test/one"
    cfg["decider"]["model"] = "test/two"
    assert d.intent("stop", timeout=10)["model"] == "test/two"


def test_the_report_counts_the_intent_questions(tmp_path):
    log = tmp_path / "shadow.jsonl"
    shadow.append({"kind": "intent", "intent": {"label": "stop", "ms": 30}, "in_time": True, "outcome": "stopped"},
                  10**6, log)
    shadow.append({"kind": "intent", "intent": None, "intent_status": "busy", "outcome": "cloud check"}, 10**6, log)
    out = shadow.report(shadow.read(log))
    assert "Intent questions: 2 short utterances" in out and "stop 1" in out and "busy (1)" in out


def test_settings_by_voice(tmp_path):
    v = decider_settings.validate
    assert v("decider.model", "") == (decider_settings.DEFAULT_MODEL, None)       # empty: the default model
    assert v("decider.model", "someone/another-model") == ("someone/another-model", None)
    assert v("decider.steps", "live") == ("live", None) and v("decider.steps", "off") == ("off", None)
    out, err = v("decider.steps", "now and then")     # words are not guessed: the valid values come back
    assert out is None and "live" in err and "off" in err
    assert v("decider.model", "rm -rf /")[1]
    assert v("decider.log_mb", "50 MB") == (50.0, None) and v("decider.log_mb", "9000")[1]
    st = Settings(tmp_path / "settings.json")
    out = run_settings_tool("update_settings", {"changes": [{"key": "decider.steps", "value": "off"},
                                                            {"key": "decider.model", "value": "someone/another-model"}]}, st)
    assert "decider.steps from live to off" in out
    cfg = decider_settings.config(st)
    assert cfg["steps"] == "off" and cfg["model"] == "someone/another-model"
