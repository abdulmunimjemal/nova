"""Size limits for novakit: no function longer than MAX_FUNCTION_LINES and no file longer than MAX_FILE_LINES.
A long function is split into named steps and a long file by job, one module per job. The only exceptions are listed
below, each with the reason it could not be split safely. The list may only shrink: an entry that is no longer needed
fails the test. novakit/app and novakit/settings are held to it by their own owners and are not counted here."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

MAX_FUNCTION_LINES = 80
MAX_FILE_LINES = 600
SKIPPED = ("novakit/app/", "novakit/settings/")

# "path" or "path:function" -> why it could not be split safely
ALLOWED_FILES: dict[str, str] = {}
ALLOWED_FUNCTIONS: dict[str, str] = {}


def measure() -> tuple[dict[str, int], dict[str, int]]:
    """(file -> lines, "file:function" -> lines) for everything over its limit."""
    files, functions = {}, {}
    for path in sorted((ROOT / "novakit").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if rel.startswith(SKIPPED):
            continue
        src = path.read_text(encoding="utf-8")
        if src.count("\n") + 1 > MAX_FILE_LINES:
            files[rel] = src.count("\n") + 1
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                lines = node.end_lineno - node.lineno + 1
                if lines > MAX_FUNCTION_LINES:
                    functions[f"{rel}:{node.name}"] = lines
    return files, functions


def test_no_file_is_over_the_limit():
    files, _ = measure()
    assert {f: n for f, n in files.items() if f not in ALLOWED_FILES} == {}, \
        f"split by job (one module per job), over {MAX_FILE_LINES} lines"
    assert set(ALLOWED_FILES) - set(files) == set(), "fixed: take these out of ALLOWED_FILES"


def test_no_function_is_over_the_limit():
    _, functions = measure()
    assert {f: n for f, n in functions.items() if f not in ALLOWED_FUNCTIONS} == {}, \
        f"split into named steps, over {MAX_FUNCTION_LINES} lines"
    assert set(ALLOWED_FUNCTIONS) - set(functions) == set(), "fixed: take these out of ALLOWED_FUNCTIONS"


def test_every_exception_says_why():
    assert all(why.strip() for why in {**ALLOWED_FILES, **ALLOWED_FUNCTIONS}.values())
