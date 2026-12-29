"""The mail and calendar sources call the Google connector module as an object (self.g.new_mail and so on),
which no import check sees. Every name they call must exist on the real module."""
import ast
from pathlib import Path

from novakit.integrations.connectors import google

ROOT = Path(__file__).resolve().parent.parent


def _called_on(path: Path, receivers: set[str]) -> set[str]:
    names = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            owner = node.func.value
            text = ast.unparse(owner)
            if text in receivers:
                names.add(node.func.attr)
    return names


def test_the_google_module_has_everything_its_callers_use():
    used = _called_on(ROOT / "novakit/integrations/mailcal.py", {"self.g", "g"})
    used |= _called_on(ROOT / "novakit/app/first_run.py", {"connectors.google"})
    assert used, "the callers were not found"
    missing = sorted(n for n in used if not hasattr(google, n))
    assert not missing, f"novakit.integrations.connectors.google lacks {missing}"
