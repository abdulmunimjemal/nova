"""The five jobs of Nova (hear, decide, act, remember, speak) stay apart, so the Nova object cannot grow back into
one file that knows everything. Static (ast, nothing is run): every import statement in the package, also those in
functions and in try/except."""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "novakit"

# Which folder belongs to which job (the longest matching prefix wins).
AREAS = {
    "hear": ("novakit.voice.listen",),
    "speak": ("novakit.voice.speak",),
    "act": ("novakit.hands",),
    "remember": ("novakit.brain.memory",),
    "decide": ("novakit.brain",),
    "app": ("novakit.app",),
}

# Imports from one job into another that must not happen: (from, to).
FORBIDDEN = {
    ("hear", "app"), ("speak", "app"), ("act", "app"), ("remember", "app"), ("decide", "app"),
    ("hear", "act"), ("speak", "act"), ("remember", "act"),
    ("act", "hear"), ("act", "speak"),
    ("remember", "hear"), ("remember", "speak"),
}

# Imports that already exist and break a rule above. Never add to this list; take entries off it as they are fixed.
KNOWN = {
    ("novakit.brain.tools_run", "novakit.app.instant"),
    ("novakit.voice.listen.hotkeys", "novakit.hands.ax"),
    ("novakit.voice.listen.hotkeys", "novakit.hands.axread"),
}

# What each service file in novakit/app/ may import of the five jobs: its own, never another's.
SERVICES = {"hear": "hear", "speak": "speak", "decide": "decide", "act": "act", "remember": "remember", "shell": None}
MAX_RUNTIME_IMPORTS = 14
MAX_FUNCTION_LINES = 80


def area_of(module: str) -> str | None:
    best = None
    for name, prefixes in AREAS.items():
        for p in prefixes:
            if (module == p or module.startswith(p + ".")) and (best is None or len(p) > best[1]):
                best = (name, len(p))
    return best[0] if best else None


def imports_of(path: Path) -> set[str]:
    """Every module a file imports; `from pkg import name` is pkg.name when that is a module, else pkg."""
    out = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            for a in node.names:
                sub = ROOT.joinpath(*node.module.split("."), a.name)
                out.add(f"{node.module}.{a.name}" if sub.is_dir() or sub.with_suffix(".py").exists() else node.module)
    return out


def module_of(path: Path) -> str:
    parts = list(path.relative_to(ROOT).with_suffix("").parts)
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def test_jobs_import_only_what_their_rules_allow():
    bad, used = [], set()
    for path in sorted(PKG.rglob("*.py")):
        mod = module_of(path)
        src = area_of(mod)
        if src is None:
            continue
        for target in imports_of(path):
            dst = area_of(target)
            if dst and dst != src and (src, dst) in FORBIDDEN:
                if (mod, target) in KNOWN:
                    used.add((mod, target))
                else:
                    bad.append(f"{mod} imports {target} ({src} must not import {dst})")
    assert not bad, "\n".join(bad)
    stale = sorted(KNOWN - used)
    assert not stale, f"fixed already, take them off KNOWN: {stale}"


def test_each_service_in_app_imports_only_its_own_job():
    for name, own in SERVICES.items():
        path = PKG / "app" / f"{name}.py"
        for target in imports_of(path):
            job = area_of(target)
            if job in (None, "app"):
                continue
            assert job == own, f"novakit/app/{name}.py imports {target}: that is the {job} job, not {own or 'any of the five'}"


def test_runtime_is_only_wiring():
    imported = {m for m in imports_of(PKG / "app" / "runtime.py") if m.startswith("novakit")}
    modules = {m for m in imported if not any(o != m and o.startswith(m + ".") for o in imported)}
    # `from novakit.app import act, ...` counts each module once, not the package too
    modules -= {"novakit.app"}
    assert len(modules) <= MAX_RUNTIME_IMPORTS, f"runtime.py imports {len(modules)} of Nova's modules: {sorted(modules)}"
    assert sum(1 for _ in (PKG / "app" / "runtime.py").open()) < 120


def test_no_long_function_in_app():
    long = []
    for path in sorted((PKG / "app").glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                n = node.end_lineno - node.lineno + 1
                if n > MAX_FUNCTION_LINES:
                    long.append(f"{path.name}:{node.name} is {n} lines")
    assert not long, "\n".join(long)
