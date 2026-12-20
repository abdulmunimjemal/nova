"""nova.py starts with fakes, answers a typed turn and an instant command, and quits cleanly
(scripts/smoke_start.py: temporary HOME and data folder, no microphone, no voice model, the Demo model)."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import smoke_start  # noqa: E402


@pytest.mark.skipif(sys.platform != "darwin", reason="Nova runs on macOS")
def test_nova_starts_answers_and_quits_with_fakes():
    r = smoke_start.run(seconds=8)
    assert r["ok"], {k: v for k, v in r.items() if k != "log"} | {"log": r["log"][-3000:]}
    assert all("novakit.ui.menubar" in a for a in r["refused"]), r["refused"]       # only the menu bar was refused
