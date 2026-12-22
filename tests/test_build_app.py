"""scripts/build_app.sh against a temp copy: it rebuilds only when an input changes, and the helper app runs Python.
NOVA_SIGNING_DIR points at an empty temp folder, so it signs ad hoc and no keychain is touched."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("swiftc") or not shutil.which("codesign"),
                                reason="needs macOS, swiftc and codesign")


def test_rebuilds_only_when_inputs_change(tmp_path):
    root = tmp_path / "nova"
    for part in ("scripts", "launcher", "assets"):
        shutil.copytree(ROOT / part, root / part)
    shutil.copy(ROOT / "VERSION", root / "VERSION")
    app = tmp_path / "Apps" / "Nova.app"
    env = {**os.environ, "NOVA_SIGNING_DIR": str(tmp_path / "no-signing")}

    def build(*args):
        r = subprocess.run(["/bin/bash", str(root / "scripts" / "build_app.sh"), *args, str(app)], env=env,
                           capture_output=True, text=True, timeout=300)
        assert r.returncode == 0, r.stderr
        return r.stdout
    build()
    exe = app / "Contents" / "MacOS" / "Nova"
    first = exe.stat().st_mtime_ns
    subprocess.run(["codesign", "--verify", "--strict", str(app)], check=True)
    assert "Building" not in build() and exe.stat().st_mtime_ns == first
    core = app / "Contents" / "Helpers" / "NovaCore.app" / "Contents" / "MacOS" / "Nova"
    r = subprocess.run([str(core), "-c", "import sys; print(sys.prefix)"], env={**os.environ, "NOVA_PYTHON": sys.executable},
                       capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == sys.prefix, r.stderr
    (root / "VERSION").write_text("9.9.9\n")
    assert "would rebuild" in build("--check")
    build()
    assert b"9.9.9" in (app / "Contents" / "Info.plist").read_bytes()
    assert not list(app.parent.glob(".Nova.app.building.*")) and not (tmp_path / "no-signing").exists()
