import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from novakit.safety import remembered  # noqa: E402
from novakit.settings import DEFAULTS, SETTINGS_TOOLS, Settings, normalize_time, run_settings_tool  # noqa: E402


@pytest.fixture
def st(tmp_path):
    return Settings(tmp_path / "settings.json")


def test_times():
    assert normalize_time("9") == "09:00"
    assert normalize_time("9pm") == "21:00"
    assert normalize_time("8.30am") == "08:30"
    assert normalize_time("12am") == "00:00"
    assert normalize_time("25:00") is None


def test_update_nested_and_dotted(st, tmp_path):
    r = st.update({"brief": {"time": "9am"}, "checks.busy_every_min": "45"})
    assert r.startswith("Changed") and "08:30 to 09:00" in r
    s = st.get()
    assert s["brief"]["time"] == "09:00" and s["checks"]["busy_every_min"] == 45
    assert json.loads((tmp_path / "settings.json").read_text())["brief"]["time"] == "09:00"
    hist = st.history()
    assert {h["key"] for h in hist} == {"brief.time", "checks.busy_every_min"}
    assert "already" in st.update({"brief.time": "09:00"})


def test_update_is_all_or_nothing(st):
    r = st.update({"brief.time": "10:00", "checks.busy_every_min": "2"})
    assert r.startswith("Nothing changed") and "between 5 and 1440" in r
    assert st.get()["brief"]["time"] == "08:30"
    assert "not a setting" in st.update({"volume": 3})
    assert st.update({"quiet_hours": "23:00 to 6am"}).startswith("Changed")
    assert st.get()["quiet_hours"] == ["23:00", "06:00"]
    assert st.update({"checks.busy_days": "mon, tuesday, Wed"}).startswith("Changed")
    assert st.get()["checks"]["busy_days"] == ["Mon", "Tue", "Wed"]
    assert st.update({"brief.enabled": "off"}).startswith("Changed")
    assert st.get()["brief"]["enabled"] is False


def test_rules_and_describe(st):
    assert st.add_rule("Never bother me about newsletters").startswith("Added")
    assert "already" in st.add_rule("never bother me about newsletters")
    st.add_rule("Tell me right away if my flight changes")
    text = st.describe()
    assert "08:30" in text and "newsletters" in text and "22:00 to 07:00" in text
    assert "more than one" not in st.remove_rule("newsletters")
    assert st.get()["rules"] == ["Tell me right away if my flight changes"]
    assert "No rule matches" in st.remove_rule("zebra")


def test_reload_when_file_changes(st, tmp_path):
    other = Settings(tmp_path / "settings.json")
    other.update({"brief.time": "07:15"}, source="ui")
    import os
    os.utime(tmp_path / "settings.json", (1, 1))  # make sure mtime differs from st's cache
    assert st.get()["brief"]["time"] == "07:15"


def test_bad_file_falls_back_to_defaults(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text('{"brief": {"time": "99:99"}, "checks": {"busy_every_min": 15}, "junk": 1}')
    s = Settings(p).get()
    assert s["brief"]["time"] == DEFAULTS["brief"]["time"] and s["checks"]["busy_every_min"] == 15
    assert "junk" not in s


def test_settings_tool(st):
    schema = SETTINGS_TOOLS[0]["input_schema"]
    assert SETTINGS_TOOLS[0]["strict"] and schema["additionalProperties"] is False
    r = run_settings_tool("update_settings", {"changes": [
        {"key": "brief.time", "value": "9:30"},
        {"key": "rules.add", "value": "Do not speak during calls"},
    ]}, st)
    assert "Added rule" in r and "09:30" in r
    r = run_settings_tool("update_settings", {"changes": [{"key": "rules.remove", "value": "calls"}]}, st)
    assert r.startswith("Removed")


def test_remembered_yeses_by_voice(st):
    def say(key, value):
        return run_settings_tool("update_settings", {"changes": [{"key": key, "value": value}]}, st)
    assert say("safety.ask_again", "") == "Nothing is remembered here."      # the brain gives the settings its yeses
    st.yeses = remembered.Yeses(st.path.with_name("yeses.json"))
    assert st.get()["safety"]["remember_yes"] is True
    assert say("safety.remember_yes", "off").startswith("Changed") and st.get()["safety"]["remember_yes"] is False
    assert "No yes is remembered" in say("safety.ask_again", "")
    st.yeses.learn({"place": "Notes", "do": "quit", "why": "closes"})
    assert "quit Notes" in say("safety.ask_again", "")
    assert say("safety.ask_again", "all") == "I will ask again before I quit Notes." and st.yeses.all() == []


def test_saved_file_round_trips_and_old_defaults_move(tmp_path):
    p = tmp_path / "settings.json"
    Settings(p).update({"brief.time": "07:45"})               # a file as Nova writes it: every key saved
    saved = json.loads(p.read_text())
    saved["screen_tasks"]["max_seconds"] = 120                 # an old default nobody chose
    saved["agents"]["delegate_timeout_s"] = 900                # a value someone chose
    del saved["meetings"]["auto_help"]
    saved["meetings"]["cards"] = "many"                        # a file from before the setting was renamed
    p.write_text(json.dumps(saved))
    s = Settings(p).get()
    assert s["brief"]["time"] == "07:45" and s["agents"]["delegate_timeout_s"] == 900
    assert s["screen_tasks"]["max_seconds"] == DEFAULTS["screen_tasks"]["max_seconds"]
    assert s["meetings"]["auto_help"] == "many"


def test_every_on_off_setting_can_be_changed_and_stays(st, tmp_path):
    flat = {}
    for group, body in DEFAULTS.items():
        for leaf, v in (body.items() if isinstance(body, dict) else []):
            if isinstance(v, bool):
                flat[f"{group}.{leaf}"] = v
    patch = {k: "off" if v else "on" for k, v in flat.items() if k != "mcp.drive_consent"}
    assert st.update(patch).startswith("Changed"), st.update(patch)
    again = Settings(tmp_path / "settings.json").get()
    assert all(again[k.split(".")[0]][k.split(".")[1]] is (not flat[k]) for k in patch)


def test_values_are_read_by_their_form(st):
    assert st.update({"checks.busy_every_min": "45 minutes", "hands.input_mode": "Dry run",
                      "compact_at_tokens": "80k", "background_model": ""}).startswith("Changed")
    s = st.get()
    assert s["checks"]["busy_every_min"] == 45 and s["hands"]["input_mode"] == "dry_run"
    assert s["compact_at_tokens"] == 80000 and s["background_model"] == ""
    r = st.update({"safety.level": "super safe"})
    assert r.startswith("Nothing changed") and "relaxed, careful, off" in r
    assert st.update({"checks.busy_every_min": "22:00 to 07:00"}).startswith("Nothing changed")


# ---- the snapshot and subscribers ------------------------------------------------------------------------------
def test_the_snapshot_is_shared_read_only_and_a_copy_is_free_to_change(st):
    snap = st.snapshot()
    assert snap is st.snapshot()                         # no copy per read
    for change in (lambda: snap.__setitem__("x", 1), lambda: snap["brief"].update(time="10:00"),
                   lambda: snap["rules"].append("x"), lambda: snap["quiet_hours"].__setitem__(0, "20:00")):
        with pytest.raises(TypeError):
            change()
    mine = st.get()
    mine["brief"]["time"] = "10:00"
    mine["rules"].append("x")
    assert st.snapshot()["brief"]["time"] != "10:00" and "x" not in st.snapshot()["rules"]
    assert isinstance(snap, dict) and json.loads(json.dumps(snap)) == mine | {"brief": snap["brief"], "rules": []}


def _wait_for(cond, s=3.0):
    import time
    end = time.monotonic() + s
    while time.monotonic() < end and not cond():
        time.sleep(0.02)
    return cond()


def test_subscribers_hear_changes_under_their_prefix_made_here_or_in_another_process(st, tmp_path):
    heard = {"brief": [], "speech": []}
    st.subscribe("brief", lambda snap: heard["brief"].append(snap["brief"]["time"]))
    st.subscribe("speech", lambda snap: heard["speech"].append(True))
    st.update({"brief.time": "08:15"})
    assert _wait_for(lambda: heard["brief"] == ["08:15"])
    other = Settings(tmp_path / "settings.json")         # the window process writes the same file
    other.update({"brief.time": "07:45"})
    assert _wait_for(lambda: heard["brief"] == ["08:15", "07:45"])
    assert st.snapshot()["brief"]["time"] == "07:45" and heard["speech"] == []
    snap = st.snapshot()
    assert snap is st.snapshot()                         # watched: served from the watcher's copy, no look at the file
