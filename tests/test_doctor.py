"""nova doctor (novakit/setup/doctor.py): agent sign-in checks, local models, fixes in plain words, open at login.
Offline: fake runners and fetchers; nothing is started, signed in to or changed."""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from novakit.setup import doctor  # noqa: E402


def test_agent_accounts_classify_without_keeping_output(tmp_path):
    outs = {"codex": (0, "Logged in using ChatGPT"), "claude": (0, '{"loggedIn": false}'), "agy": (1, "")}

    def finder(binary, env, home):
        return f"/usr/local/bin/{binary}"

    def runner(argv, env, cwd, timeout):
        assert "HOME" in env and "ANTHROPIC_API_KEY" not in env
        return outs[Path(argv[0]).name]
    found = doctor.agent_accounts(env={"HOME": str(tmp_path), "ANTHROPIC_API_KEY": "x", "PATH": "/usr/bin"},
                                  home=tmp_path, runner=runner, finder=finder)
    assert found == {"codex": doctor.SIGNED_IN, "claude": doctor.SIGNED_OUT, "antigravity": doctor.SIGNED_OUT}
    rows = doctor.agent_summary(found)
    assert rows[0]["route"] and not rows[1]["route"]


def test_agent_missing_and_timeout(tmp_path):
    found = doctor.agent_accounts(env={"HOME": str(tmp_path)}, home=tmp_path,
                                  runner=lambda *a: None, finder=lambda b, e, h: None if b == "agy" else "/x/" + b)
    assert found["antigravity"] == doctor.MISSING
    assert found["codex"] == doctor.TIMED_OUT


def test_codex_api_key_only():
    assert doctor._classify_codex(0, "Logged in using an API key") == doctor.API_KEY_ONLY
    assert doctor._classify_codex(1, "") == doctor.SIGNED_OUT


def test_the_model_and_its_key_wherever_it_is_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(doctor, "data_dir", lambda: tmp_path)
    st = doctor.settings.Settings(tmp_path / "settings.json")
    monkeypatch.setattr(doctor.keys, "key_source", lambda vendor: "Keychain" if vendor == "gemini" else None)
    st.update({"provider.name": "gemini"})
    assert doctor.model_status() == {"provider": "Gemini", "model": "gemini-3.1-flash-lite", "key": "Keychain", "has_key": True}
    st.update({"provider.name": "openai"})
    assert not doctor.model_status()["has_key"]
    st.update({"provider.name": "chatgpt"})
    assert doctor.model_status()["has_key"] and not doctor.model_status()["key"]      # its plan is the key


def test_fixes_in_plain_words():
    rep = {"permissions": [{"name": "Screen Recording", "ok": False, "status": "off", "why": "x"}], "model": {"has_key": False, "provider": "Anthropic"},
           "pieces": [{"ok": False, "fix": "Run install.sh to rebuild it."}], "nova": {}}
    out = doctor.fixes(rep)
    assert any("Screen Recording" in f and "Privacy & Security" in f for f in out)
    assert any("no key for Anthropic" in f for f in out)
    assert "Run install.sh to rebuild it." in out
    rep["pieces"][0].update(name="Audio helper", detail="out of date")
    text = doctor.format_report({**rep, "version": "1.0.0", "nova": {"ok": False},
                                 "login": {"enabled": False, "plist": True},
                                 "model": {"provider": "Anthropic", "model": "m", "key": "", "has_key": False},
                                 "agents": [], "fixes": out, "clicks": ["model-a: 2 clicks, 1 changed nothing, 0 failed"]})
    assert "model-a: 2 clicks, 1 changed nothing" in text
    assert "To fix (3)" in text and "not running" in text
    assert "\u2014" not in text


def test_set_login_item_uses_launchctl_enable_only(tmp_path, monkeypatch):
    monkeypatch.setattr(doctor, "AGENT_PLIST", tmp_path / "local.nova.assistant.plist")
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        return SimpleNamespace(returncode=0)
    r = doctor.set_login_item(True, run=run)
    assert r["ok"] and r["enabled"]
    assert calls[0][:2] == ["launchctl", "enable"] and calls[0][2].endswith("/local.nova.assistant")
    assert (tmp_path / "local.nova.assistant.plist").exists()
    r = doctor.set_login_item(False, run=run)
    assert calls[1][:2] == ["launchctl", "disable"]
    assert not any(a[1] in ("bootstrap", "kickstart", "load", "start") for a in calls)


def test_trusted_executable_refuses_world_writable(tmp_path):
    exe = tmp_path / "codex"
    exe.write_text("#!/bin/sh\n")
    os.chmod(exe, 0o777)
    assert doctor.trusted_executable(exe) is None


def test_no_input_monitoring():
    """Nova reads key state and idle counters (novakit/voice/listen/hotkeys.py, novakit/hands/takeover.py), which need no Input Monitoring, so
    neither doctor nor setup asks for it."""
    from novakit.ui import setup_api
    assert "Input Monitoring" not in doctor.PANES
    assert "Input Monitoring" not in [r["name"] for r in doctor.permissions()]
    assert "Input Monitoring" not in [name for name, _title, _why in setup_api.PERMISSIONS]
