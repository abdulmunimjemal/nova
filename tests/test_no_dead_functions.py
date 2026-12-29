"""A module-level function in novakit that nothing refers to is dead code: delete it, or list it below with the reason
it is called from outside Python code."""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# name -> why nothing in the sources mentions it
ALLOWED: dict[str, str] = {}

TEXT_SUFFIXES = {".py", ".swift", ".sh", ".json", ".plist", ".js", ".html"}


def _words(src: str) -> set[str]:
    return set(re.findall(r"\w+", src))


def _referenced() -> set[str]:
    """Every name used anywhere outside its own def: names, attributes, imports, strings (not docstrings), and the
    words of the non-Python sources (the macOS app, scripts)."""
    seen: set[str] = set()
    for sub in ("novakit", "tests", "scripts", "macapp", "bench", "launcher"):
        for f in (ROOT / sub).rglob("*"):
            if not f.is_file() or f.suffix not in TEXT_SUFFIXES or f.stat().st_size > 2_000_000:
                continue
            if "build" in f.relative_to(ROOT).parts or ".build" in f.parts:
                continue
            try:
                src = f.read_text()
            except (OSError, UnicodeDecodeError):
                continue
            if f.suffix != ".py":
                seen |= _words(src)
                continue
            tree = ast.parse(src)
            docs = {id(n.body[0].value) for n in ast.walk(tree)
                    if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                    and n.body and isinstance(n.body[0], ast.Expr)
                    and isinstance(n.body[0].value, ast.Constant) and isinstance(n.body[0].value.value, str)}
            for n in ast.walk(tree):
                if isinstance(n, ast.Name):
                    seen.add(n.id)
                elif isinstance(n, ast.Attribute):
                    seen.add(n.attr)
                elif isinstance(n, ast.alias):
                    seen.add(n.name.split(".")[-1])
                elif isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs:
                    seen |= _words(n.value)
    nova = ROOT / "nova.py"
    if nova.exists():
        seen |= _words(nova.read_text())
    return seen


def test_no_function_is_defined_and_never_used():
    seen = _referenced()
    dead = []
    for f in sorted((ROOT / "novakit").rglob("*.py")):
        for n in ast.parse(f.read_text()).body:
            if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if n.decorator_list or n.name.startswith("__") or n.name in ALLOWED:
                continue
            if n.name not in seen:
                dead.append(f"{f.relative_to(ROOT)}:{n.lineno} {n.name}")
    assert not dead, "defined but never referenced (delete, or allow with a reason):\n" + "\n".join(dead)
