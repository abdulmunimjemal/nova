"""The local decider in shadow: prefix caches, scoring over valid labels, pruning, the shadow log and its report,
settings by voice, and the hooks beside the cloud router. A fake backend only: no MLX model is loaded, nothing is
clicked and no live Mac state is read."""
import json
import threading
import time

import pytest

from novakit.app.commands import CommandsMixin
from novakit.brain.decide import local
from novakit.brain.decide import router as router_mod
from novakit.brain.decide import shadow
from novakit.settings import Settings, run_settings_tool
from novakit.settings import decider as decider_settings

VIEW = "\n".join(["App: Mail | window: Inbox", "Focused: TextField 'Search'",
                  "e1 Button 'Reply'", "e2 Button 'Forward'", "e3 Button 'Archive'", "e4 Button 'Delete'",
                  "e5 TextField 'Search' value='invoices'", "e6 Button 'Bold' disabled"])


class FakeBackend:
    """Characters as tokens; a cache is the list of tokens read so far. Logits favour the road named by a word in
    the request, and the candidate whose line holds the request's last word."""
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
        if text.strip() in local.ROADS or len(text.strip()) == 1:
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
        text = "".join(chr(t) for t in cache)
        req = text.rsplit("Request: ", 1)[1].split("\n", 1)[0]
        names = {v: k.strip() for k, v in self.ids.items()}
        if "Candidates for the control" in text:
            last = req.split()[-1].lower()
            block = text.split("Candidates for the control the request clicks:\n", 1)[1]
            want = next((ln.split(":", 1)[0] for ln in block.splitlines() if last in ln.lower()), None)
            return [5.0 if names[i] == want else 0.0 for i in ids]
        road = "think" if "carefully" in req else "act" if req.split()[0] in ("click", "press") else "model"
        return [3.0 if names[i] == road else 0.0 for i in ids]

    def close(self):
        pass


def make(tmp_path, mode="shadow", factory=FakeBackend, **cfg):
    c = {"decider": {"mode": mode, "model": "test/fake-model", **cfg}}
    return local.LocalDecider(c, backend_factory=factory, log_path=tmp_path / "shadow.jsonl")


@pytest.fixture(autouse=True)
def _fresh():
    FakeBackend.instances.clear()


# ------------------------------------------------------------------------------------------------ pure parts
def test_softmax_over_valid_labels_only():
    p = local.softmax_pick(["act", "model", "think"], [2.0, 0.0, 0.0])
    assert p["label"] == "act" and abs(sum(p["probs"].values()) - 1) < 1e-3
    assert 0.7 < p["p"] < 0.8 and abs(p["gap"] - (p["p"] - p["probs"]["model"])) < 1e-3


def test_candidates_parse_the_view_lines():
    cands = local.candidates(VIEW)
    assert [c["id"] for c in cands] == ["e1", "e2", "e3", "e4", "e5", "e6"]
    assert cands[2]["role"] == "AXButton" and cands[5]["enabled"] is False


def test_prune_keeps_the_match_and_reading_order():
    lines = [f"e{i} Button 'Item {i}'" for i in range(1, 80)] + ["e99 Button 'Archive'"]
    kept = local.prune("click archive", local.candidates("\n".join(lines)), 40)
    assert len(kept) == 40 and any(c["id"] == "e99" for c in kept)
    order = [int(c["id"][1:]) for c in kept]
    assert order == sorted(order)


def test_candidate_lines_are_short():
    long_row, bold, field = local.candidates("e13 Row 'Sam Lee, Project update, 9:00 AM, the latest numbers for the "
                                             "quarter'\ne6 Button 'Bold' disabled\ne5 TextField 'Search' value='x y'")
    assert local.short_line(long_row) == "Row 'Sam Lee, Project update, 9:00...'"
    assert local.short_line(bold) == "Button 'Bold' disabled" and local.short_line(field) == "TextField 'Search'"


def test_cloud_click_id_only_for_clicks():
    assert local.cloud_click_id([{"do": "key", "keys": "cmd+b"}, {"do": "click", "id": "e3"}]) == "e3"
    assert local.cloud_click_id([{"do": "type", "text": "hi"}]) is None


# ------------------------------------------------------------------------------------------------ decisions
def test_road_and_element_by_scoring(tmp_path):
    d = make(tmp_path)
    out = d.decide("click archive", "Mail", VIEW, [], click_id="e3", timeout=10)
    assert out["status"] == "ok" and out["road"] == "act" and out["p"] > 0.8
    assert out["element"]["id"] == "e3" and out["element"]["cloud_id"] == "e3" and out["element"]["in_candidates"]
    assert d.decide("carefully weigh my options", "Mail", VIEW, [], timeout=10)["road"] == "think"
    assert d.decide("tidy this up", "Mail", VIEW, [], timeout=10)["road"] == "model"


def test_system_cache_is_built_once_and_the_view_early(tmp_path):
    d = make(tmp_path, intent="shadow")
    assert d.prepare("Mail", VIEW, [{"name": "archive", "when": "archive the open email"}])
    assert d.wait_idle(10)
    be = FakeBackend.instances[0]
    assert sum(1 for f in be.fed if f.startswith("<sys>")) == 1
    views_read = sum(1 for f in be.fed if "Window view:" in f)
    out = d.decide("click archive", "Mail", VIEW, [{"name": "archive", "when": "archive the open email"}], timeout=10)
    assert out["prefix_ready"] is True
    assert sum(1 for f in be.fed if "Window view:" in f) == views_read          # not read again
    other = d.decide("click archive", "Mail", VIEW + "\ne7 Button 'Junk'", [], timeout=10)
    assert other["prefix_ready"] is False
    assert sum(1 for f in be.fed if f.startswith("<sys>")) == 1                   # the system text never again


def test_the_kept_prefix_is_copied_not_changed(tmp_path):
    d = make(tmp_path, intent="shadow")
    d.prepare("Mail", VIEW, [])
    d.wait_idle(10)
    before = list(d._prefix[1])
    d.decide("click archive", "Mail", VIEW, [], click_id="e3", timeout=10)
    assert d._prefix[1] == before


def test_no_early_view_read_while_the_intent_check_is_live(tmp_path):
    d = make(tmp_path)                                  # intent live, road in shadow: speech start stays free
    assert d.prepare("Mail", VIEW, []) is False


def test_early_prefill_off_reads_nothing_early(tmp_path):
    d = make(tmp_path, early_prefill=False)
    assert d.prepare("Mail", VIEW, []) is False
    assert d._thread is None


# ------------------------------------------------------------------------------------------------ shadow and safety
def test_shadow_logs_both_answers(tmp_path):
    d = make(tmp_path)
    cloud = {"route": "act", "steps": [{"do": "click", "id": "e3"}], "say": "Archived", "ms": 870.2}
    acts = [{"name": "archive", "when": "archive the open email", "steps": [{"do": "key", "keys": "e"}]}]
    assert d.shadow("click archive", "Mail", VIEW, acts, cloud)
    assert d.wait_idle(10)
    rows = shadow.read(tmp_path / "shadow.jsonl")
    assert len(rows) == 1
    r = rows[0]
    assert r["text"] == "click archive" and r["app"] == "Mail" and r["view"] == VIEW
    assert r["actions"] == [{"name": "archive", "when": "archive the open email"}]
    assert r["cloud"] == {"road": "act", "steps": [{"do": "click", "id": "e3"}], "ms": 870.2}
    assert r["local"]["road"] == "act" and r["element"]["id"] == "e3" and r["model"] == "test/fake-model"


def test_shadow_never_waits_for_a_slow_load(tmp_path):
    gate = threading.Event()

    class Slow(FakeBackend):
        def __init__(self, name):
            gate.wait(5)
            super().__init__(name)
    d = make(tmp_path, factory=Slow)
    t0 = time.perf_counter()
    d.shadow("click archive", "Mail", VIEW, [], {"route": "model", "ms": 1})
    d.prepare("Mail", VIEW, [])
    assert time.perf_counter() - t0 < 0.2
    gate.set()
    assert d.wait_idle(10)


def test_missing_mlx_is_unavailable_and_logs_the_cloud_only(tmp_path):
    calls = []

    def missing(name):
        calls.append(name)
        raise ImportError("No module named 'mlx_lm'", name="mlx_lm")
    d = make(tmp_path, factory=missing)
    for _ in range(2):
        assert d.shadow("click archive", "Mail", VIEW, [], {"route": "model", "ms": 3})
        assert d.wait_idle(10)
    assert d.status.startswith("unavailable") and len(calls) == 1           # not tried again every turn
    rows = shadow.read(tmp_path / "shadow.jsonl")
    assert len(rows) == 2 and rows[0]["local"] is None and "unavailable" in rows[0]["local_status"]
    assert rows[0]["cloud"]["road"] == "model"


def test_missing_weights_are_unavailable(tmp_path):
    def missing(name):
        raise FileNotFoundError("test/fake-model is not downloaded")
    d = make(tmp_path, factory=missing)
    assert d.decide("click archive", "Mail", VIEW, [], timeout=10)["status"].startswith("unavailable")


def test_a_failing_model_never_stops_the_worker(tmp_path):
    class Broken(FakeBackend):
        def logits(self, *a):
            raise RuntimeError("metal")
    d = make(tmp_path, factory=Broken)
    d.shadow("click archive", "Mail", VIEW, [], {"route": "act", "steps": [], "ms": 1})
    d.wait_idle(10)
    rows = shadow.read(tmp_path / "shadow.jsonl")
    assert rows[0]["local"] is None and rows[0]["local_status"].startswith("error")
    d.shadow("click archive", "Mail", VIEW, [], {"route": "act", "steps": [], "ms": 1})
    assert d.wait_idle(10) and len(shadow.read(tmp_path / "shadow.jsonl")) == 2


def test_mode_off_runs_nothing(tmp_path):
    d = make(tmp_path, mode="off")
    assert not d.enabled()
    assert d.shadow("click archive", "Mail", VIEW, [], {"route": "model"}) is False
    assert d.prepare("Mail", VIEW, []) is False
    assert d._thread is None and not (tmp_path / "shadow.jsonl").exists()


def test_switching_off_unloads_the_model(tmp_path):
    cfg = {"decider": {"mode": "shadow", "model": "test/fake-model"}}
    d = local.LocalDecider(cfg, backend_factory=FakeBackend, log_path=tmp_path / "s.jsonl")
    d.decide("click archive", "Mail", VIEW, [], timeout=10)
    assert d.backend is not None
    cfg["decider"]["mode"] = "off"                   # the intent question still uses the model: kept
    d.prepare("Mail", VIEW, [])
    assert d.wait_idle(10) and d.backend is not None
    cfg["decider"].update(intent="off", steps="off")   # nothing uses it now: unloaded
    d.prepare("Mail", VIEW, [])
    assert d.wait_idle(10) and d.backend is None


def test_a_new_model_setting_loads_that_model(tmp_path):
    cfg = {"decider": {"mode": "shadow", "model": "test/one"}}
    d = local.LocalDecider(cfg, backend_factory=FakeBackend, log_path=tmp_path / "s.jsonl")
    assert d.decide("click archive", "Mail", VIEW, [], timeout=10)["model"] == "test/one"
    cfg["decider"]["model"] = "test/two"
    assert d.decide("click archive", "Mail", VIEW, [], timeout=10)["model"] == "test/two"


# ------------------------------------------------------------------------------------------------ the log
def test_log_rotates_and_report_reads_both(tmp_path):
    p = tmp_path / "shadow.jsonl"
    for i in range(30):
        shadow.append({"i": i, "pad": "x" * 100}, 1000, p)
    assert p.exists() and (tmp_path / "shadow.1.jsonl").exists()
    assert p.stat().st_size <= 1000
    got = [r["i"] for r in shadow.read(p)]
    assert got == sorted(got) and got[-1] == 29


def test_log_text_is_redacted(tmp_path):
    secret = "sk-ant-api03-" + "Ab3dE5gH7jK9mN1pQ3sT5vX7zB9cD1fG3hJ5"
    job = {"text": f"type {secret}", "app": "Notes", "view": f"e1 TextField 'Key' value='{secret}'",
           "actions": [], "cloud": {"route": "act", "steps": [{"do": "type", "text": secret}], "ms": 1}, "t": 0}
    rec = shadow.record(job, None, "unavailable", "m")
    assert secret not in json.dumps(rec)


def _row(cloud, local_road, p, ms, ready=True, el=None):
    return {"cloud": {"road": cloud, "ms": 900}, "element": el,
            "local": {"road": local_road, "p": p, "ms": ms, "prefix_ready": ready, "prefix_ms": 400}}


def test_report_numbers():
    rows = [_row("act", "act", 0.95, 40, el={"cloud_id": "e3", "id": "e3", "ms": 60, "in_candidates": True}),
            _row("act", "model", 0.55, 50, el={"cloud_id": "e4", "id": "e2", "ms": 70, "in_candidates": False}),
            _row("model", "model", 0.99, 45),
            _row("think", "act", 0.6, 300, ready=False),
            {"cloud": {"road": "model", "ms": 800}, "local": None, "local_status": "unavailable: MLX"}]
    s = shadow.summary(rows)
    assert s["rows"] == 5 and s["scored"] == 4 and s["agree"] == 2
    assert s["per_road"]["act"] == {"n": 2, "agree": 1, "local": {"act": 1, "model": 1}}
    assert s["elements"]["agree"] == 1 and s["elements"]["in_candidates"] == 1
    assert s["latency"]["cold"] == [700.0] and sorted(s["latency"]["prefix_ready"]) == [40.0, 45.0, 50.0]
    b = {x["range"][0]: x for x in s["buckets"]}
    assert b[0.5]["n"] == 2 and b[0.5]["agree"] == 0 and b[0.97]["agree"] == 1
    text = shadow.report(rows)
    assert "Road agreement: 2/4 (50%)" in text and "unavailable: MLX (1)" in text and "p95" in text


def test_report_command_with_no_log(tmp_path, capsys):
    assert shadow.main([str(tmp_path / "none.jsonl")]) == 0
    assert "No shadow log yet" in capsys.readouterr().out


# ------------------------------------------------------------------------------------------------ settings
def test_settings_by_voice(tmp_path):
    v = decider_settings.validate
    assert v("decider.mode", "on") == ("shadow", None)
    assert v("decider.mode", "Shadow mode") == ("shadow", None)
    assert v("decider.mode", "turn it off")[1] and v("decider.mode", "disabled") == ("off", None)
    assert v("decider.model", "the default model") == (decider_settings.DEFAULT_MODEL, None)
    assert v("decider.model", "someone/another-model") == ("someone/another-model", None)
    assert v("decider.steps", "on") == ("live", None) and v("decider.steps", "off") == ("off", None)
    assert v("decider.steps", "now and then")[1]
    assert v("decider.model", "rm -rf /")[1]
    assert v("decider.log_mb", "50 MB") == (50.0, None) and v("decider.log_mb", "9000")[1]
    st = Settings(tmp_path / "settings.json")
    out = run_settings_tool("update_settings", {"changes": [{"key": "decider.mode", "value": "off"},
                                                            {"key": "decider.model", "value": "someone/another-model"}]}, st)
    assert "decider.mode from shadow to off" in out
    cfg = decider_settings.config(st)
    assert cfg["mode"] == "off" and cfg["model"] == "someone/another-model"


def test_config_defaults_and_bad_values():
    cfg = decider_settings.config({})
    assert cfg["mode"] == "shadow" and cfg["model"] == decider_settings.DEFAULT_MODEL and cfg["early_prefill"]
    assert cfg["intent"] == "live" and cfg["intent_model"] == cfg["model"] == cfg["load_model"]
    assert cfg["intent_threshold"] == 0.85 and cfg["steps"] == "live"
    bad = decider_settings.config({"decider": {"mode": "loud", "log_mb": "lots"}})
    assert bad["mode"] == "shadow" and bad["log_bytes"] == 20 * 1024 * 1024


# ------------------------------------------------------------------------------------------------ hooks
class FakeDecider:
    def __init__(self, on=True, boom=False):
        self.on, self.boom, self.calls = on, boom, []

    def enabled(self):
        return self.on

    def prepare(self, *a):
        self.calls.append(("prepare", a))
        return True

    def ask_road(self, text, app=""):
        from novakit.brain.decide import road
        a = road.Ask(text)
        a.answer({"road": "quick", "p": 0.9, "ms": 50.0})
        return a

    def shadow(self, *a):
        if self.boom:
            raise RuntimeError("no")
        self.calls.append(("shadow", a))
        return True


class Brain:
    def __init__(self):
        self.settings = type("S", (), {"get": lambda s: {"router": {"mode": "live"},
                                                         "provider": {"name": "anthropic"}}})()
        self.keys = type("K", (), {"client": None, "vendor": "anthropic"})()

    def front_app_name(self):
        return "Mail"

    def fast_model_id(self):
        return "fast"


class Nova(CommandsMixin):
    def __init__(self, decider):
        self.brain = Brain()
        if decider is not None:
            self.decider = decider


def test_the_router_hands_its_inputs_and_answer_to_the_shadow(monkeypatch):
    answer = {"route": "model", "ms": 812.0}

    class FakeRouter:
        def __init__(self, *a, **k):
            pass

        def route(self, text, app, view, actions):
            return dict(answer)
    monkeypatch.setattr(router_mod, "Router", FakeRouter)
    fd = FakeDecider()
    assert Nova(fd).route_request("click archive", VIEW) is None          # the cloud's road, unchanged
    (kind, (text, app, view, actions, r)), = fd.calls
    assert (kind, text, app, view, r) == ("shadow", "click archive", "Mail", VIEW, answer)
    assert isinstance(actions, list)
    assert Nova(FakeDecider(boom=True)).route_request("click archive", VIEW) is None
    assert Nova(None).route_request("click archive", VIEW) is None


def test_speech_start_prepares_only_when_on():
    fd = FakeDecider()
    Nova(fd)._decider_prepare(VIEW)
    assert fd.calls and fd.calls[0][0] == "prepare" and fd.calls[0][1][:2] == ("Mail", VIEW)
    off = FakeDecider(on=False)
    Nova(off)._decider_prepare(VIEW)
    Nova(fd)._decider_prepare(None)
    assert off.calls == [] and len(fd.calls) == 1
    Nova(None)._decider_prepare(VIEW)
