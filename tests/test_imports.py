"""Every module imports, and every import statement in the repo points at something that exists.

The second check is static (ast, nothing is run), so it also covers imports inside functions and inside
try/except: many of Nova's imports are lazy (`import handswire` inside a method) or optional
(`try: import connectors except Exception: connectors = None`). After a module moves, a stale import of
that kind fails only when that code path runs, or worse, quietly turns a feature off. These tests catch
it at once. Module names given as strings count too (pytest.importorskip("ax") would otherwise turn a whole
test file into a skip). They also cover `python -m` entry points (the `nova` command, shell scripts, subprocess
calls) and code passed to `python -c` as a plain string (bench/nightly.py).
"""
from __future__ import annotations

import ast
import importlib.machinery
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SKIP_DIRS = {".git", "private-notes", "__pycache__", ".venv", "venv", ".scratch", ".pytest_cache", "node_modules",
             ".claude", "docs"}   # .claude/worktrees: other copies of the repo; docs: research scripts, not Nova
# Folders whose files run as scripts or tests, with their own folder on sys.path (plus bench and scripts,
# which tests put on sys.path to test the benches and the CI gate).
SCRIPT_DIRS = {"bench", "scripts", "tests", "docs"}
# Imports that do not resolve on purpose: optional packages that are not installed, guarded at the call.
ALLOWED_MISSING = {"msgpack", "onnx_asr", "onnxruntime"}
# Folders whose files also run as scripts (novakit/ui/overlay/companion.py runs by path): their own folder comes last.
SELF_DIRS = {"novakit/ui/overlay"}


def repo_files() -> list[Path]:
    out = []
    for dp, dn, fn in os.walk(ROOT):
        dn[:] = sorted(d for d in dn if d not in SKIP_DIRS)
        out += [Path(dp) / f for f in sorted(fn) if f.endswith(".py")]
    return out


def package_modules() -> list[str]:
    """Importable modules: top-level .py files and packages (folders with __init__.py), recursively."""
    mods = []
    for dp, dn, fn in os.walk(ROOT):
        rel = Path(dp).relative_to(ROOT)
        dn[:] = sorted(d for d in dn if d not in SKIP_DIRS and d not in SCRIPT_DIRS and not d.startswith("."))
        if rel != Path(".") and not (Path(dp) / "__init__.py").exists():
            dn[:] = []
            continue
        for f in sorted(fn):
            if f.endswith(".py"):
                parts = list(rel.parts) + [f[:-3]]
                if parts[-1] == "__init__":
                    parts = parts[:-1]
                if parts:
                    mods.append(".".join(parts))
    return mods


# ------------------------------------------------------------------ 1. everything imports
def test_every_module_imports():
    """In a fresh interpreter (-I: no user site, no PYTHON* variables), as Nova.app runs it."""
    code = (
        "import importlib, json, sys\n"
        f"sys.path.insert(0, {str(ROOT)!r})\n"
        "bad = []\n"
        f"for m in {package_modules()!r}:\n"
        "    try:\n"
        "        importlib.import_module(m)\n"
        "    except BaseException as e:\n"
        "        bad.append([m, repr(e)[:300]])\n"
        "print(json.dumps(bad))\n")
    r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=180, cwd=ROOT)
    assert r.returncode == 0, r.stderr[-2000:]
    bad = json.loads(r.stdout.strip().splitlines()[-1])
    assert bad == [], bad


def test_nova_imports_from_the_repo_root():
    """`import nova` (tests, benches, novakit/voice/live/agent.py) is nova.py, the entry module, never a package."""
    code = "import nova, sys; print(nova.__file__); sys.exit(0 if hasattr(nova, 'main') else 1)"
    r = subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(ROOT)!r}); {code}"],
                       capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert r.returncode == 0, r.stderr[-2000:]
    assert Path(r.stdout.strip().splitlines()[-1]) == ROOT / "nova.py"


# ------------------------------------------------------------------ 2. every import statement resolves
_SITE = [p for p in sys.path if p.endswith(("site-packages", "lib-dynload")) or "site-packages" in p]


def _defined_names(path: Path) -> set[str] | None:
    """Top-level names a module defines (None: it has a module __getattr__ or a star import, so anything goes)."""
    tree = ast.parse(path.read_text(), str(path))
    names: set[str] = set()

    def visit(body):
        for n in body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(n.name)
            elif isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.For, ast.With)):
                targets = n.targets if isinstance(n, ast.Assign) else [getattr(n, "target", None)]
                if isinstance(n, ast.With):
                    targets = [i.optional_vars for i in n.items]
                for t in targets:
                    for x in ast.walk(t) if t is not None else []:
                        if isinstance(x, ast.Name):
                            names.add(x.id)
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                for a in n.names:
                    if a.name == "*":
                        raise LookupError
                    names.add((a.asname or a.name).split(".")[0])
            if isinstance(n, (ast.If, ast.Try, ast.With, ast.For, ast.While)):
                for field in ("body", "orelse", "finalbody"):
                    visit(getattr(n, field, []) or [])
                for h in getattr(n, "handlers", []) or []:
                    visit(h.body)
    try:
        visit(tree.body)
    except LookupError:
        return None
    return None if "__getattr__" in names else names


def _find(name: str, roots: list[str]):
    """Resolve a dotted module name against roots then site-packages, without importing anything."""
    top, *rest = name.split(".")
    if top in sys.builtin_module_names or top in sys.stdlib_module_names:
        return "stdlib"
    spec = importlib.machinery.PathFinder.find_spec(top, roots) or importlib.machinery.PathFinder.find_spec(top, _SITE)
    if spec is None:
        return None
    for part in rest:
        locs = list(spec.submodule_search_locations or [])
        if not locs:
            return None
        spec = importlib.machinery.PathFinder.find_spec(part, locs)
        if spec is None:
            return None
    return spec


def _roots_for(path: Path) -> list[str]:
    rel = path.relative_to(ROOT)
    roots = [str(ROOT)]
    if rel.parts[0] in SCRIPT_DIRS:
        roots[:0] = [str(path.parent), str(ROOT / "bench"), str(ROOT / "scripts")]
    elif rel.parent.as_posix() in SELF_DIRS:
        roots.append(str(path.parent))
    return roots


def _package_of(path: Path) -> list[str]:
    rel = path.relative_to(ROOT)
    parts = list(rel.parts[:-1])
    return parts


_BY_NAME = {"importorskip", "import_module", "__import__"}


def _imports(tree: ast.AST):
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and n.args and isinstance(n.args[0], ast.Constant) \
                and isinstance(n.args[0].value, str) and getattr(n.func, "attr", getattr(n.func, "id", "")) in _BY_NAME:
            yield n.lineno, 0, n.args[0].value, None       # pytest.importorskip("ax"): a moved module skips silently
        elif isinstance(n, ast.Import):
            for a in n.names:
                yield n.lineno, 0, a.name, None
        elif isinstance(n, ast.ImportFrom):
            for a in n.names:
                yield n.lineno, n.level, n.module or "", a.name


def _check_tree(tree, path: Path, problems: list, roots=None):
    roots = roots or _roots_for(path)
    for line, level, mod, name in _imports(tree):
        where = f"{path.relative_to(ROOT)}:{line}"
        if level:
            pkg = _package_of(path)
            base = pkg[: len(pkg) - (level - 1)] if level > 1 else pkg
            full = ".".join(base + ([mod] if mod else []))
            search = [str(ROOT)]
        else:
            full, search = mod, roots
        if full.split(".")[0] in ALLOWED_MISSING:
            continue
        spec = _find(full, search)
        if spec is None:
            problems.append(f"{where}: no module {full!r}")
            continue
        if name is None or name == "*" or spec == "stdlib" or not spec.origin or not spec.origin.startswith(str(ROOT)) \
                or any(spec.origin.startswith(str(ROOT / v) + "/") for v in (".venv", "venv")):
            continue
        if spec.submodule_search_locations and importlib.machinery.PathFinder.find_spec(
                name, list(spec.submodule_search_locations)):
            continue                                           # from package import submodule
        defined = _defined_names(Path(spec.origin))
        if defined is not None and name not in defined:
            problems.append(f"{where}: {full!r} has no {name!r}")


def _dash_c_code(tree: ast.AST):
    """Code strings given to `python -c` in an argument list: [..., "-c", "import x\\n..."]."""
    for n in ast.walk(tree):
        if isinstance(n, (ast.List, ast.Tuple)):
            for a, b in zip(n.elts, n.elts[1:]):
                if isinstance(a, ast.Constant) and a.value == "-c" and isinstance(b, ast.Constant) \
                        and isinstance(b.value, str):
                    yield b.value


def _import_lines_in_strings(tree: ast.AST):
    """Import lines inside string constants: code a test writes to a file or a harness runs, and usage
    examples in docstrings. A moved module there fails only when that code runs, or never."""
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and "import " in n.value and "\n" in n.value:
            for i, line in enumerate(n.value.splitlines()):
                text = line.strip().split(";")[0]
                if not (text.startswith("import ") or (text.startswith("from ") and " import " in text)):
                    continue
                try:
                    stmt = ast.parse(text)
                except SyntaxError:
                    continue
                for s in stmt.body:
                    s.lineno = n.lineno + i
                yield stmt


def test_every_import_statement_resolves():
    problems: list[str] = []
    for path in repo_files():
        tree = ast.parse(path.read_text(), str(path))
        _check_tree(tree, path, problems)
        for code in _dash_c_code(tree):                    # run from the repo root (cwd=ROOT)
            try:
                _check_tree(ast.parse(code), path, problems, roots=[str(ROOT)])
            except SyntaxError:
                pass
        for stmt in _import_lines_in_strings(tree):
            _check_tree(stmt, path, problems, roots=_roots_for(path) + [str(ROOT)])
    assert problems == [], "\n".join(problems)


# ------------------------------------------------------------------ 3. `python -m` entry points
_DASH_M = [re.compile(r"""-m\s+([A-Za-z_][\w.]*)"""), re.compile(r"""["']-m["']\s*,\s*["']([A-Za-z_][\w.]*)["']""")]
_NOT_OURS = {"pytest", "pip", "venv", "http.server", "json.tool", "freefall.cli", "freefall"}


def test_every_dash_m_entry_point_resolves():
    files = [ROOT / "nova", ROOT / "install.sh", *sorted(ROOT.glob("*.sh")), *sorted((ROOT / "scripts").glob("*")),
             *repo_files()]
    problems = []
    for f in dict.fromkeys(files):
        if not f.is_file():
            continue
        for rx in _DASH_M:
            for m in rx.finditer(f.read_text(errors="replace")):
                name = m.group(1).rstrip(".")
                if name in _NOT_OURS or name.split(".")[0] in _NOT_OURS:
                    continue
                if _find(name, [str(ROOT)]) is None:
                    problems.append(f"{f.relative_to(ROOT)}: -m {name}")
    assert problems == [], problems


# ------------------------------------------------------------------ 4. the test guards themselves
def test_conftest_guards_reach_real_modules():
    """conftest.py stubs live Mac readers by module name and skips a module that does not import, so a moved
    module would silently lose its guard. Every module and reader named there must exist."""
    spec = importlib.util.spec_from_file_location("_nova_conftest", ROOT / "tests" / "conftest.py")
    conf = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(conf)
    for mod, readers in conf._LIVE_READERS.items():
        m = importlib.import_module(mod)
        for name in readers:
            assert hasattr(m, name), f"{mod}.{name}"


def test_the_window_server_finds_the_real_modules(tmp_path):
    """novakit/ui/backend.py loads Store, Memory, Skills and Settings by module name and falls back to "missing" quietly."""
    code = (f"import sys, json; sys.path.insert(0, {str(ROOT)!r})\n"
            "from novakit.ui.backend import Backend\n"
            "print(json.dumps(Backend.auto().sources))\n")
    env = {**os.environ, "NOVA_DATA_DIR": str(tmp_path), "HOME": str(tmp_path)}
    r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=120, cwd=ROOT,
                       env=env)
    assert r.returncode == 0, r.stderr[-2000:]
    assert json.loads(r.stdout.strip().splitlines()[-1]) == {k: "real" for k in ("store", "memory", "skills",
                                                                                   "settings")}


# ------------------------------------------------------------------ 6. no lazy imports of Nova's own modules
# A running Nova keeps the code it started with. An import inside a function loads a module only when that
# code first runs, maybe after the files on disk changed (an update, a merge), so Nova would mix old and new
# code. Imports of novakit modules therefore sit at the top of each file. The exceptions are import cycles,
# listed here with the reason, and modules that load something heavy; each site carries a comment.
ALLOWED_LAZY = {
    ("novakit/voice/speak/pocket.py", "novakit.voice.speak.pocket_net"): "loads MLX: only when the voice speaks",
    ("novakit/ui/overlay/companion.py", "novakit.ui.overlay.controller"): "loads AppKit: only when the companion runs",
    ("novakit/ui/overlay/companion.py", "novakit.ui.overlay.draw_shots"): "loads AppKit: only for --draw-shots",
    ("novakit/brain/providers/keys.py", "novakit.settings"): "settings imports the providers' address check",
    ("novakit/setup/doctor.py", "novakit.ui.server"): "ui.server's backend imports setup.doctor; only the self-test "
                                                     "starts a window server",
    ("novakit/setup/doctor.py", "novakit.ui.shots"): "ui.shots imports ui.server, which imports setup.doctor; "
                                                    "only the self-test takes screenshots",
}


def _lazy_local_imports():
    found = []
    files = sorted((ROOT / "novakit").rglob("*.py")) + [ROOT / "nova.py"]
    for path in files:
        rel = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_text(), rel)

        def visit(node, in_func):
            for c in ast.iter_child_nodes(node):
                f = in_func or isinstance(c, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
                if in_func and isinstance(c, (ast.Import, ast.ImportFrom)):
                    if isinstance(c, ast.ImportFrom) and c.level:
                        pkg = list(path.relative_to(ROOT).parts[:-1])
                        base = pkg[: len(pkg) - (c.level - 1)] if c.level > 1 else pkg
                        mods = [".".join(base + ([c.module] if c.module else []))]
                    elif isinstance(c, ast.ImportFrom):
                        mods = [c.module or ""]
                    else:
                        mods = [a.name for a in c.names]
                    for m in mods:
                        if m.split(".")[0] in ("novakit", "nova"):
                            if isinstance(c, ast.ImportFrom) and _find(f"{m}.{c.names[0].name}", [str(ROOT)]):
                                m = f"{m}.{c.names[0].name}"
                            found.append((rel, m, c.lineno))
                visit(c, f)
        visit(tree, False)
    return found


def test_no_lazy_imports_of_novas_own_modules():
    found = _lazy_local_imports()
    bad = [f"{rel}:{line}: {mod}" for rel, mod, line in found if (rel, mod) not in ALLOWED_LAZY]
    assert bad == [], "move these imports to the top of the file:\n" + "\n".join(bad)
    stale = sorted(set(ALLOWED_LAZY) - {(rel, mod) for rel, mod, _ in found})
    assert stale == [], f"no longer lazy, drop from ALLOWED_LAZY: {stale}"
