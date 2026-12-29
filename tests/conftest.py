"""Test-wide guards: nothing a test runs may open apps, links or folders, or script the user's apps, and
no test may depend on what is on this Mac's screen right now.

A test that needs those paths fakes them itself (monkeypatch after these fixtures wins). Anything that slips
through raises instead of really opening System Settings or a web page on this Mac.
"""
import atexit
import os
import shutil
import subprocess
import tempfile

import pytest

# Before anything of Nova is imported: whatever a test forgets to place elsewhere lands here, never in the user's own data.
os.environ["NOVA_DATA_DIR"] = _data = tempfile.mkdtemp(prefix="nova-tests-")
atexit.register(shutil.rmtree, _data, ignore_errors=True)

_REFUSED = {"open", "osascript"}


def _check(args):
    argv = args if isinstance(args, (list, tuple)) else str(args).split()
    if argv and str(argv[0]).rsplit("/", 1)[-1] in _REFUSED:
        raise RuntimeError(f"tests may not run {argv[0]!r}: fake it")


class _GuardedPopen(subprocess.Popen):
    def __init__(self, args, *a, **k):
        _check(args)
        super().__init__(args, *a, **k)


@pytest.fixture(autouse=True)
def _never_open_for_real(monkeypatch):
    monkeypatch.setattr(subprocess, "Popen", _GuardedPopen)     # subprocess.run goes through Popen too
    try:
        from novakit.hands import opener

        def refuse(*a, **k):
            raise RuntimeError("tests may not open apps or links: fake opener.perform")
        monkeypatch.setattr(opener, "perform", refuse)
    except Exception:
        pass
    try:                     # no test sees another test's user name (user_profile.attach is process-wide)
        from novakit.core import user as user_profile
        monkeypatch.setattr(user_profile, "_settings", None)
    except Exception:
        pass
    yield


# Readers of live UI state (focus, the front app, secure input, windows). Each stub returns that reader's own
# "nothing there" value. Without them a test's verdict changed with whatever the user had focused, for example
# typing was refused because a password field elsewhere had turned on secure input.
_LIVE_READERS = {
    "novakit.platform.mic_users": {"recording": []},
    "novakit.safety.rules": {"secure_input_on": False},
    "novakit.hands.ax": {"secure_input_on": False},
    "novakit.hands.apps": {"front_app": {}},
    "novakit.hands.axread": {"focused_element": {}, "element_at": {}},
    "novakit.hands.computer": {"front_window": {}},
    "novakit.brain.safety_glue": {"chrome_page": ()},
    "novakit.hands.capture": {"list_windows": []},
    # the talk key and the other shortcuts poll the keyboard: a test never reads this Mac's keys
    "novakit.voice.listen.hotkeys": {"_quartz_key_state": False, "_quartz_flags": 0, "_quartz_other_since": 1e9},
}
_LIVE_ON_PURPOSE = {"test_ax.py"}      # tests of the AX layer itself: they check types, not what they read


@pytest.fixture(autouse=True)
def _no_live_mac_state(request, monkeypatch):
    if request.node.path.name in _LIVE_ON_PURPOSE:
        yield
        return
    import importlib
    for mod, readers in _LIVE_READERS.items():
        try:
            m = importlib.import_module(mod)
        except Exception:
            continue
        for name, nothing in readers.items():
            if hasattr(m, name):
                monkeypatch.setattr(m, name, lambda *a, _v=nothing, **k: type(_v)(_v))
    yield


@pytest.fixture(autouse=True)
def _no_live_app_or_shell_facts(monkeypatch):
    """What an app declares and which interpreters and quarantined files this Mac has are read from the machine in
    production; a test gets fixed facts: no app declares anything, a fixed set of interpreters, nothing is quarantined."""
    from novakit.safety import appkind, shellcheck
    appkind.set_reader(lambda bundle_id: None)
    shellcheck.set_interpreters(["sh", "bash", "zsh", "dash", "python3", "perl", "ruby", "node"])
    monkeypatch.setattr(shellcheck, "quarantined", lambda path: False)
    yield
    appkind.set_reader(lambda bundle_id: None)
    shellcheck.set_interpreters(None)


@pytest.fixture(autouse=True)
def _no_real_agent_configs(monkeypatch, tmp_path):
    """No test reads the real ~/.claude.json or ~/.codex: the MCP server list looks in an empty tmp home. A name that is not
    there any more must fail here: passed over, it would let tests reach the real ones."""
    from novakit.integrations import mcp_find
    from novakit.integrations.connectors import google_gws as Ggws
    monkeypatch.setattr(mcp_find, "HOME", tmp_path / "no-agent-home")    # never created: nothing there
    monkeypatch.setattr(mcp_find, "KNOWN", tmp_path / "claude-mcp.json")
    mcp_find.clear_cache()
    monkeypatch.setattr(Ggws, "CONFIG_ROOT", tmp_path / "no-gws-accounts")
    yield


@pytest.fixture(autouse=True)
def _own_attempt_ledger(monkeypatch, tmp_path):
    """Each test starts with an empty ledger of tried routes: one test's routes never show in another's screen results."""
    from types import SimpleNamespace
    from novakit.hands import attempts
    monkeypatch.setattr(attempts, "paths", SimpleNamespace(data_dir=lambda: tmp_path))


@pytest.fixture(autouse=True)
def _fresh_provider_state(monkeypatch, tmp_path):
    """No test reads or writes the real learned-reasoning file, and no provider hold leaks between tests."""
    try:
        from novakit.brain.providers import chat_completions, runtime_errors
        monkeypatch.setattr(chat_completions, "REASONING_MEMO", tmp_path / "openrouter-reasoning.json")
        runtime_errors.TRACKER.clear()
        monkeypatch.setattr(runtime_errors.TRACKER, "key_hash", lambda vendor: "")
    except Exception:
        pass
    yield
