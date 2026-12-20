"""The package scheme: nova.py stays the entry module and `import nova` stays nova.py; the code moves into the
`novakit` package, which can never shadow it.

Why not a `nova/` package next to nova.py (the plan's first idea): the `nova` command is a shell script at the
repo root (install.sh links ~/.local/bin/nova to it), so a folder of that name cannot exist; and if it did, a
package beats a module of the same name on sys.path, so `import nova` in the tests, the benches and
novakit/voice/live/agent.py would silently get the package instead of nova.py.
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _run(code: str) -> str:
    r = subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(ROOT)!r})\n{code}"],
                       capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert r.returncode == 0, r.stderr[-2000:]
    return r.stdout.strip().splitlines()[-1]


def test_the_nova_command_is_a_file_and_nothing_named_nova_is_a_package():
    assert (ROOT / "nova").is_file() and not (ROOT / "nova").is_dir()
    assert (ROOT / "nova.py").is_file()
    assert not (ROOT / "novakit" / "nova").exists() and not (ROOT / "novakit" / "nova.py").exists()


def test_import_nova_is_nova_py_even_with_novakit_imported_first():
    out = _run("import novakit, nova; print(nova.__file__ + '|' + novakit.__file__)")
    nova_file, kit_file = out.split("|")
    assert Path(nova_file) == ROOT / "nova.py"
    assert Path(kit_file) == ROOT / "novakit" / "__init__.py"


def test_importing_the_package_loads_nothing_else():
    """novakit/__init__.py is empty: importing a piece (novakit.core.store) never drags in nova.py or the rest."""
    out = _run("before = set(sys.modules); import novakit\n"
               "print(sorted(m for m in set(sys.modules) - before))")
    assert out == "['novakit']"


def test_every_package_folder_has_an_init():
    for d in (ROOT / "novakit").rglob("*"):
        if d.is_dir() and d.name != "__pycache__" and any(d.glob("*.py")):
            assert (d / "__init__.py").exists(), d


def test_safety_modules_reach_each_other_through_the_module():
    """The safety gate was one file. Split, each part calls the others as rules.ask(...), opening.open_link(...),
    never through a copied name (from novakit.safety.rules import ask), so a test that patches a name on its own
    module (conftest: rules.secure_input_on) reaches every caller."""
    import ast
    bad = []
    for f in sorted((ROOT / "novakit" / "safety").glob("*.py")):
        for n in ast.walk(ast.parse(f.read_text())):
            if isinstance(n, ast.ImportFrom) and (n.module or "").startswith("novakit.safety."):
                bad.append(f"{f.name}:{n.lineno}")
    assert bad == []


def test_folders_are_defined_once():
    """Nova's folders live in novakit/core/paths.py. A module that spells one out again would miss a test's
    patch of paths.DATA or paths.KEY_DIR and could write into the real folder."""
    import re
    pattern = re.compile(r'"Application Support" / "Nova"|"Logs" / "voice-assistant"|"\.config" / "voice-assistant"')
    hits = []
    for f in sorted(ROOT.rglob("*.py")):
        rel = f.relative_to(ROOT).as_posix()
        if rel.startswith(("tests/", "bench/", "scripts/", ".")) or rel == "novakit/core/paths.py":
            continue
        for i, line in enumerate(f.read_text(errors="replace").splitlines(), 1):
            if pattern.search(line):
                hits.append(f"{rel}:{i}")
    assert hits == []


def test_nova_py_holds_no_state_so_nothing_loads_twice():
    """Nova.app runs nova.py as __main__; tests, benches and old callers `import nova`. Python then loads
    nova.py twice (as __main__ and as nova). Before the split that meant two copies of Brain, Nova and every
    module-level setting; now nova.py only calls novakit.app.main.main, so the second load holds nothing and
    every novakit module, and each class, exists once."""
    code = f"""
import runpy, sys
sys.path.insert(0, {str(ROOT)!r})
import novakit.app.main as m
calls = []
m.main = lambda: calls.append(1)
runpy.run_path({str(ROOT / "nova.py")!r}, run_name="__main__")
import nova
assert calls == [1], calls
state = sorted(k for k in vars(nova) if not k.startswith("__"))
assert state == ["Path", "main", "sys"], state
files = [f for f in (getattr(x, "__file__", None) for x in list(sys.modules.values())) if f and f.startswith({str(ROOT)!r})
         and not f.startswith(({str(ROOT / ".venv")!r} + "/", {str(ROOT / "venv")!r} + "/"))]
twice = sorted({{f for f in files if f and files.count(f) > 1}})
assert twice == [], twice
owners = [name for name, mod in list(sys.modules.items())
          for cls in ("Brain", "Nova", "Listener") if isinstance(getattr(mod, cls, None), type)
          and getattr(mod, cls).__module__ == name and name.startswith("novakit")]
assert sorted(owners) == ["novakit.app.runtime", "novakit.brain.brain", "novakit.voice.listen.listener"], owners
print("ok")
"""
    assert _run(code) == "ok"
    import ast
    tree = ast.parse((ROOT / "nova.py").read_text())
    kinds = [type(n).__name__ for n in tree.body]
    assert set(kinds) <= {"Expr", "Import", "ImportFrom", "If"}, kinds


def test_one_flag_says_whether_the_safety_gate_loaded():
    """Code that can run without the safety gate checks novakit.safety.loaded.ok, never a try/except of its own:
    one patch turns the gate off for every caller, and the parts are reached as loaded.gate, loaded.approvals."""
    import re
    own_guard = re.compile(r"except Exception:\s*\n\s*safety_\w+ = ")
    hits = [f.relative_to(ROOT).as_posix() for f in sorted((ROOT / "novakit").rglob("*.py"))
            if own_guard.search(f.read_text())]
    assert hits == []
    from novakit.safety import loaded
    assert loaded.ok and loaded.gate.gate and loaded.approvals.Approvals
