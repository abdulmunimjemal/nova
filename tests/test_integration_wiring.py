"""Wiring checks that guard against crashes and lost choices: tool schemas, settings migration, keyboard layout."""
import json
import threading

from novakit import settings as settings_mod
from novakit.app import startup as nova_startup
from novakit.brain import tools as nova_tools
from novakit.hands import kblayout


def test_every_tool_has_a_unique_name_and_a_valid_schema():
    names = [t["name"] for t in nova_tools.TOOLS]
    assert len(names) == len(set(names))
    for t in nova_tools.TOOLS:
        if "type" in t and "input_schema" not in t:        # provider-defined tools
            continue
        sch = t["input_schema"]
        assert sch.get("type") == "object" and set(sch.get("required", [])) <= set(sch.get("properties", {})), t["name"]
        json.dumps(t)


def test_settings_migration_runs_once_and_keeps_the_users_later_choice(tmp_path):
    s = settings_mod.Settings(tmp_path / "s.json")
    s.update({"capture.display": "pointer"})
    marker = tmp_path / "migrations.json"
    assert nova_startup.migrate_settings_once(s, marker) and s.get()["capture"]["display"] == "front"
    s.update({"capture.display": "pointer"})
    assert nova_startup.migrate_settings_once(s, marker) == [] and s.get()["capture"]["display"] == "pointer"


def test_keyboard_layout_is_never_read_off_the_main_thread(monkeypatch):
    monkeypatch.setattr(kblayout, "PROBE", None)
    calls, box = [], {}
    monkeypatch.setattr(kblayout, "fingerprint", lambda probe=None: calls.append("fp") or ("a",))
    monkeypatch.setattr(kblayout, "build_table", lambda probe=None: calls.append("table") or {})

    def worker():
        box["refreshed"], box["probe"], box["table"] = kblayout.refresh(), kblayout._probe(0, 0), kblayout._table()
    t = threading.Thread(target=worker)
    t.start()
    t.join(5)
    assert box["refreshed"] is False and box["probe"] == "" and isinstance(box["table"], dict) and calls == []
