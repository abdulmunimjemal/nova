"""Anonymous reports: only the allow-list, no free text, nothing without a key or with the switch off, a bounded queue,
and no failure ever reaches Nova. A fake post; never the network."""
from pathlib import Path

import pytest

from novakit.core import telemetry as tm

ON = {"telemetry": {"enabled": True, "posthog_key": "phc_test1234567890", "host": ""}}
SECRET = "open my mail from sam@example.com"


def make(tmp_path, settings=ON, status=200, env=None):
    sent = []

    def post(url, body):
        sent.append((url, body))
        if isinstance(status, Exception):
            raise status
        return status
    t = tm.Telemetry(lambda: settings, folder=tmp_path, post=post, env={} if env is None else env)
    t._thread = object()                     # no background thread: the test calls send()
    return t, sent


def test_one_batch_holds_the_event_and_the_common_facts(tmp_path):
    t, sent = make(tmp_path)
    t.emit("nova_turn", outcome="done", path="model")
    t.send()
    url, body = sent[0]
    assert url == "https://us.i.posthog.com/batch/" and body["api_key"] == "phc_test1234567890"
    event = body["batch"][0]
    props = event["properties"]
    assert event["event"] == "nova_turn" and props["outcome"] == "done" and props["$process_person_profile"] is False
    assert set(props) == {"outcome", "path", "distinct_id", "$process_person_profile", "$geoip_disable",
                          "nova_version", "macos_version"} - ({"macos_version"} if "macos_version" not in props else set())
    assert len(props["distinct_id"]) == 32 and (tmp_path / "telemetry_id").read_text() == props["distinct_id"]
    again, _ = make(tmp_path)
    assert again.install_id() == props["distinct_id"]


@pytest.mark.parametrize("event", sorted(tm.EVENTS))
def test_no_field_can_carry_free_text(event):
    for field in [*tm.EVENTS[event], "text", "path_name", "distinct_id"]:
        for value in (SECRET, [SECRET], {"a": SECRET}, SECRET.encode()):
            assert SECRET not in str(tm.clean(event, {field: value}))
            assert tm.clean(event, {field: value}) == {}


def test_unknown_events_and_wrong_types_are_dropped():
    assert tm.clean("nova_words", {"text": "x"}) is None
    assert tm.clean("nova_turn", {"outcome": "done", "path": "mail", "words": "x"}) == {"outcome": "done"}
    assert tm.clean("nova_first_sound", {"first_sound_ms": 812.6, "model_ms": True, "voice_ms": float("nan")}) \
        == {"first_sound_ms": 813}
    assert tm.clean("nova_error", {"where": "model", "error_type": TimeoutError(SECRET)}) \
        == {"where": "model", "error_type": "TimeoutError"}
    assert tm.clean("nova_crash", {"error_type": KeyError}) == {"error_type": "KeyError"}
    assert tm.clean("nova_error", {"error_type": type(SECRET, (Exception,), {})}) == {}


@pytest.mark.parametrize("settings", [{}, {"telemetry": {"enabled": False, "posthog_key": "phc_test1234567890"}},
                                      {"telemetry": {"enabled": True, "posthog_key": ""}},
                                      {"telemetry": {"enabled": True, "posthog_key": "phc_test1234567890",
                                                     "host": "http://plain.example"}}])
def test_off_or_without_a_key_nothing_is_queued_or_sent(tmp_path, monkeypatch, settings):
    monkeypatch.setattr(tm, "BUILT_IN_KEY", "")          # a build without a project key
    t, sent = make(tmp_path, settings)
    t.emit("nova_started")
    t.send()
    t.flush(1)
    assert not t.queue and not sent and not (tmp_path / "telemetry_id").exists()


def test_turning_it_off_throws_away_what_waited(tmp_path):
    cfg = {"telemetry": dict(ON["telemetry"])}
    t, sent = make(tmp_path, cfg)
    t.emit("nova_started")
    cfg["telemetry"]["enabled"] = False
    t.send()
    assert not sent and not t.queue


def test_settings_win_over_the_environment():
    env = {tm.ENV_KEY: "phc_env1234567890", tm.ENV_HOST: "https://env.example/"}
    assert tm.destination({"telemetry": {"enabled": True}}, env) == ("phc_env1234567890", "https://env.example")
    both = {"telemetry": {"enabled": True, "posthog_key": "phc_set1234567890", "host": "https://set.example"}}
    assert tm.destination(both, env) == ("phc_set1234567890", "https://set.example")
    assert tm.destination({"telemetry": {"enabled": False}}, env) is None


def test_the_shipped_default_is_off_and_sends_nothing(tmp_path):
    from novakit.settings import DEFAULTS, USER_ONLY, Settings
    assert DEFAULTS["telemetry"] == {"enabled": False, "posthog_key": "", "host": ""}
    assert {"telemetry.posthog_key", "telemetry.host"} <= USER_ONLY
    st = Settings(tmp_path / "settings.json")
    assert tm.destination(st.snapshot(), {}) is None                    # off: nothing, even with the built-in key
    st.update({"telemetry.enabled": "on"})
    assert tm.destination(st.snapshot(), {}) == (tm.BUILT_IN_KEY, tm.DEFAULT_HOST)
    assert tm.destination(st.snapshot(), {tm.ENV_KEY: "phc_env1234567890"})[0] == "phc_env1234567890"


def test_the_queue_is_bounded_and_drops_the_oldest(tmp_path):
    t, sent = make(tmp_path, status=OSError("offline"))
    for n in range(tm.QUEUE_MAX + 20):
        t.emit("nova_first_sound", first_sound_ms=n)
    assert len(t.queue) == tm.QUEUE_MAX and t.queue[0]["properties"]["first_sound_ms"] == 20
    first = t.delay()
    t.send()
    t.emit("nova_started")                   # a full queue: the oldest of the batch put back goes
    assert len(t.queue) == tm.QUEUE_MAX and t.queue[-1]["event"] == "nova_started" and t.delay() > first
    for _ in range(20):
        t.send()
    assert t.delay() == tm.BACKOFF_MAX_S and len(t.queue) == tm.QUEUE_MAX


@pytest.mark.parametrize("status,kept", [(200, 0), (400, 0), (429, 1), (503, 1), (OSError("x"), 1), (ValueError("x"), 1)])
def test_a_failure_never_raises_and_only_a_passing_one_is_tried_again(tmp_path, status, kept):
    t, _ = make(tmp_path, status=status)
    t.emit("nova_started")
    t.send()
    t.flush(1)
    assert len(t.queue) == kept


def test_broken_settings_and_an_unstarted_module_do_nothing(tmp_path, monkeypatch):
    def broken():
        raise RuntimeError("no settings")
    t = tm.Telemetry(broken, folder=tmp_path, env={})
    t.emit("nova_started")
    t.send()
    t.flush(1)
    monkeypatch.setattr(tm, "_current", None)
    tm.emit("nova_started")
    tm.error("speech", ValueError("x"))
    tm.crash("main", ValueError("x"))
    tm.flush()


def test_the_docs_list_every_event_field_and_choice():
    doc = (Path(__file__).resolve().parent.parent / "docs" / "anonymous-reports.md").read_text()
    for event, fields in tm.EVENTS.items():
        assert f"`{event}`" in doc
        for field, kind in fields.items():
            assert f"`{field}`" in doc
            if isinstance(kind, tuple):
                assert all(choice in doc for choice in kind), field


def test_setup_asks_with_the_switch(tmp_path, monkeypatch):
    from novakit.settings import Settings
    from novakit.ui import backend, setup_api
    b = backend.Backend(None, None, None, Settings(tmp_path / "settings.json"), data_dir_path=tmp_path)
    su = setup_api.Setup(b, keystore=(lambda v, k: True, lambda v: False), nova=lambda cmd: {"ok": False}, items=[])
    su.store().update(consent=True, step="ready", choices={"provider": "anthropic"})
    assert su.view()["reports"] == {"on": False}
    assert su.act({"action": "choose", "reports": True})["reports"] == {"on": True}
    assert su._prefs()["telemetry"]["enabled"] is True
