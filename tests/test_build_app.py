"""scripts/build_app.sh and scripts/signing.sh, run against temp folders.

No keychain is created or opened: NOVA_SIGNING_DIR points at an empty temp folder, so the build signs ad
hoc and signing.sh reports that there is no identity (it never touches a keychain that does not exist).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("swiftc")
                                or not shutil.which("codesign"), reason="needs macOS, swiftc and codesign")


def env(tmp: Path) -> dict:
    return {**os.environ, "NOVA_SIGNING_DIR": str(tmp / "no-signing")}


def sh(args, tmp, timeout=300):
    return subprocess.run(["/bin/bash", *map(str, args)], env=env(tmp), capture_output=True, text=True,
                          timeout=timeout)


def test_signing_without_identity(tmp_path):
    s = ROOT / "scripts" / "signing.sh"
    r = sh([s, "identity"], tmp_path)
    assert r.returncode == 1 and r.stdout == ""
    r = sh([s, "status"], tmp_path)
    assert r.returncode == 0 and "scripts/signing.sh ensure" in r.stdout
    target = tmp_path / "x"
    target.write_text("x")
    r = sh([s, "sign", target], tmp_path)
    assert r.returncode == 1 and "no \"Nova Local Signing\" identity" in r.stderr
    assert sh([s, "sign", tmp_path / "missing"], tmp_path).returncode == 2
    assert not (tmp_path / "no-signing").exists()


def designated(app: Path) -> str:
    r = subprocess.run(["codesign", "-dr", "-", str(app)], capture_output=True, text=True)
    return next(line for line in (r.stdout + r.stderr).splitlines() if "designated =>" in line)


def test_rebuilds_only_when_inputs_change(tmp_path):
    root = tmp_path / "nova"                      # a copy, so VERSION can change without touching the repo
    for part in ("scripts", "launcher", "assets"):
        shutil.copytree(ROOT / part, root / part)
    shutil.copy(ROOT / "VERSION", root / "VERSION")
    build = root / "scripts" / "build_app.sh"
    app = tmp_path / "Apps" / "Nova.app"

    r = sh([build, app], tmp_path)
    assert r.returncode == 0, r.stderr
    assert "Building Nova.app" in r.stdout and "signed ad hoc" in r.stderr
    exe = app / "Contents" / "MacOS" / "Nova"
    first = (exe.stat().st_mtime_ns, designated(app))
    subprocess.run(["codesign", "--verify", "--strict", str(app)], check=True)

    r = sh([build, app], tmp_path)                # nothing changed: left exactly as it was
    assert r.returncode == 0 and "up to date" in r.stdout and "Building" not in r.stdout
    assert (exe.stat().st_mtime_ns, designated(app)) == first
    assert "up to date" in sh([build, "--check", app], tmp_path).stdout

    core = app / "Contents" / "Helpers" / "NovaCore.app"      # runs the Python code under Nova's name
    subprocess.run(["codesign", "--verify", "--strict", str(core)], check=True)
    assert b"<key>LSUIElement</key><true/>" in (core / "Contents" / "Info.plist").read_bytes()
    r = subprocess.run([str(core / "Contents" / "MacOS" / "Nova"), "-c",
                        "import sys, numpy; from AppKit import NSBundle; "
                        "print(sys.prefix, NSBundle.mainBundle().infoDictionary()['CFBundleName'])"],
                       env={**os.environ, "NOVA_PYTHON": sys.executable}, capture_output=True, text=True, timeout=60)
    assert r.stdout.split() == [sys.prefix, "Nova"], r.stderr

    (root / "VERSION").write_text("9.9.9\n")       # an Info.plist input changed
    assert "would rebuild" in sh([build, "--check", app], tmp_path).stdout
    r = sh([build, app], tmp_path)
    assert r.returncode == 0 and "Building Nova.app" in r.stdout
    assert b"9.9.9" in (app / "Contents" / "Info.plist").read_bytes()
    assert designated(app) != first[1]            # ad hoc: a new build is a new code hash
    assert not list(app.parent.glob(".Nova.app.building.*"))
    assert (app / "Contents" / "Resources" / "AppIcon.icns").is_file()
    assert b"<key>CFBundleIconFile</key><string>AppIcon</string>" in (app / "Contents" / "Info.plist").read_bytes()

    icon = root / "assets" / "icon" / "AppIcon.icns"   # a new icon is a new input too
    icon.write_bytes(icon.read_bytes() + b"\0")
    assert "would rebuild" in sh([build, "--check", app], tmp_path).stdout
