"""Layers: an import goes from a higher layer to a lower one, never back up. Today's exceptions are listed in ALLOWED;
the list may only shrink (a new upward import fails, and so does an entry that is no longer needed). Settings and core
are held to it with no exception: settings gets an area's rule by registration (novakit/settings/registry.py), and the
log gets its redactor by injection."""
import ast
import io
import json
import os
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path

from novakit import setting_specs  # noqa: F401  (every area's setting rules)
from novakit.core import log as core_log
from novakit.settings import Settings, registry

ROOT = Path(__file__).resolve().parent.parent
RANK = {"core": 0, "settings": 1, "platform": 1, "safety": 2, "speech": 3, "agent": 3, "brain": 3, "hands": 3,
        "voice": 3, "model": 3, "assistant": 4, "integrations": 5, "app": 6, "ui": 6, "setup": 6}
ALLOWED = {
    ("novakit/assistant/meeting/answers.py", "integrations"),
    ("novakit/assistant/meeting/session.py", "integrations"),
    ("novakit/assistant/proactive.py", "integrations"),
    ("novakit/brain/brain.py", "assistant"),
    ("novakit/brain/mail_tools.py", "integrations"),
    ("novakit/brain/safety_glue.py", "assistant"),
    ("novakit/brain/tools.py", "assistant"),
    ("novakit/brain/tools_run.py", "app"),
    ("novakit/brain/tools_run.py", "assistant"),
    ("novakit/brain/tools.py", "integrations"),
    ("novakit/hands/draw.py", "ui"),
    ("novakit/integrations/delegate.py", "setup"),
    ("novakit/integrations/delegate_agents.py", "setup"),
    ("novakit/integrations/delegate_memory.py", "setup"),
    ("novakit/integrations/delegate_services.py", "setup"),
    ("novakit/integrations/mcp_client.py", "setup"),
}


def upward_imports() -> set[tuple[str, str]]:
    """(file, package above it) for every import of novakit code, also those inside functions."""
    out = set()
    for path in sorted((ROOT / "novakit").rglob("*.py")):
        parts = path.relative_to(ROOT / "novakit").parts
        if len(parts) < 2 or parts[0] not in RANK:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [node.module] if isinstance(node, ast.ImportFrom) and node.module else \
                [a.name for a in node.names] if isinstance(node, ast.Import) else []
            for name in names:
                dst = name.split(".")[1] if name.startswith("novakit.") and name.count(".") else ""
                if dst in RANK and RANK[dst] > RANK[parts[0]]:
                    out.add((path.relative_to(ROOT).as_posix(), dst))
    return out


def test_no_new_import_goes_up_and_the_allowlist_only_shrinks():
    found = upward_imports()
    assert found - ALLOWED == set(), "a new import from a lower layer to a higher one"
    assert ALLOWED - found == set(), "fixed: take these out of ALLOWED"


def test_settings_and_core_import_only_below_themselves():
    assert not {f for f, _ in upward_imports() if f.startswith(("novakit/settings/", "novakit/core/"))}


def test_every_rule_settings_expects_is_registered_by_its_area():
    for key, owner in registry.expected().items():
        spec = registry.find(key)
        assert spec is not None and spec.owner == owner, key


def test_a_key_whose_rule_is_not_loaded_is_refused_never_let_through(tmp_path, monkeypatch):
    st = Settings(tmp_path / "settings.json")
    monkeypatch.setitem(registry._specs, "pointer.url", None)
    monkeypatch.delitem(registry._specs, "pointer.url")
    out = st.update({"pointer.url": "ws://example.com:9/ws"})
    assert "only be changed in Nova" in out and st.get()["pointer"]["url"] == ""


def test_the_log_redacts_with_the_redactor_the_safety_layer_gave_it():
    secret = "sk-ant-api03-" + "Ab3dE5gH7jK9mN1pQ3sT5vX7zB9cD1fG3hJ5"
    buf = io.StringIO()
    with redirect_stdout(buf):
        core_log.log(f"key {secret}")
    assert secret not in buf.getvalue() and "key" in buf.getvalue()


ENTRIES = ("novakit.app.main", "novakit.ui.backend", "novakit.ui.server", "novakit.ui.native", "novakit.setup.flow",
           "novakit.setup.doctor", "novakit.integrations.mcp_server", "novakit.integrations.agents_bridge")


def test_every_process_entry_gives_the_log_its_redactor(tmp_path):
    """Core cannot reach the redactor itself, so each module a process starts from must load it."""
    for entry in ENTRIES:
        r = subprocess.run([sys.executable, "-c", "import importlib, sys; importlib.import_module(sys.argv[1]); "
                            "from novakit.core import log; print(log._redact is not None)", entry],
                           capture_output=True, text=True, timeout=120, cwd=ROOT,
                           env={**os.environ, "HOME": str(tmp_path), "NOVA_DATA_DIR": str(tmp_path)})
        assert r.stdout.strip().splitlines()[-1:] == ["True"], (entry, r.stderr[-500:])


def test_every_package_has_a_layer():
    packages = {p.parent.name for p in (ROOT / "novakit").glob("*/__init__.py")}
    assert packages - set(RANK) == set(), "give the new package its layer in RANK"


# Each process that may change settings, and one change for every area that registers a rule.
WRITERS = ("novakit.app.runtime", "novakit.ui.server", "novakit.ui.backend", "novakit.ui.backend_app", "novakit.ui.native",
           "novakit.ui.menubar", "novakit.ui.overlay.companion", "novakit.ui.overlay.controller", "novakit.setup.flow",
           "novakit.setup.update", "novakit.setup.doctor", "novakit.integrations.mcp_server",
           "novakit.integrations.agents_bridge", "novakit.brain.providers.cli")
CHANGES = {"speech.language": "fr", "speech.engine": "whisper-small", "speech.server_url": "http://127.0.0.1:8178/v1",
           "hotkeys.open": "control+option+cmd+n", "pointer.url": "ws://127.0.0.1:8765/ws",
           "provider.base_url": "https://llm.example.com/v1", "router.by": "local"}
WRITE = """
import importlib, json, sys
importlib.import_module(sys.argv[1])
from novakit.settings import Settings, registry
st = Settings(sys.argv[2])
changes = json.loads(sys.argv[3])
print(json.dumps({"missing": [k for k in registry.expected() if registry.missing(k)],
                  "said": st.update(changes), "flat": {k: st.get()[k.split(".")[0]][k.split(".")[1]] for k in changes}}))
"""


def test_every_writer_process_started_alone_changes_a_key_of_every_area(tmp_path):
    assert {k for k in registry.expected()} >= set(CHANGES) - {"speech.server_url"}
    for entry in WRITERS:
        r = subprocess.run([sys.executable, "-c", WRITE, entry, str(tmp_path / f"{entry}.json"), json.dumps(CHANGES)],
                           capture_output=True, text=True, timeout=120, cwd=ROOT,
                           env={**os.environ, "HOME": str(tmp_path), "NOVA_DATA_DIR": str(tmp_path)})
        assert r.returncode == 0, (entry, r.stderr[-800:])
        got = json.loads(r.stdout.strip().splitlines()[-1])
        assert got["missing"] == [], entry
        assert "only be changed in Nova" not in got["said"], (entry, got["said"])
        assert got["flat"] == CHANGES, (entry, got["said"])
