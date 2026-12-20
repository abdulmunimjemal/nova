#!/bin/sh
# Check a Nova DMG (ported from Freefall's scripts/check_dmg.sh): attach it
# read-only and hidden from Finder (-nobrowse, nothing opened) at a temporary
# mount point, check what is inside, run its installer in --check mode (which
# changes nothing), then detach.
#
#   scripts/check_dmg.sh path/to/Nova-X.Y.Z.dmg
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DMG="${1:?usage: scripts/check_dmg.sh path/to/Nova-X.Y.Z.dmg}"
PY="$ROOT/.venv/bin/python"
fail() { printf 'FAIL: %s\n' "$1" >&2; exit 1; }
[ -f "$DMG" ] || fail "no DMG at $DMG"

echo "== verify the image"
hdiutil verify -quiet "$DMG" || fail "hdiutil verify failed"

MNT="$(mktemp -d "${TMPDIR:-/tmp}/nova-dmg-check.XXXXXX")"
SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/nova-dmg-install.XXXXXX")"
cleanup() {
  hdiutil detach -quiet "$MNT" 2>/dev/null || hdiutil detach -quiet -force "$MNT" 2>/dev/null || true
  rmdir "$MNT" 2>/dev/null || true
  rm -rf "$SCRATCH"
}
trap cleanup EXIT INT TERM
echo "== attach read-only, hidden from Finder"
hdiutil attach -quiet -nobrowse -readonly -noautoopen -mountpoint "$MNT" "$DMG"
N="$MNT/Nova"

echo "== contents"
for f in "READ ME.txt" Nova/nova.py Nova/install.sh Nova/VERSION Nova/requirements.txt Nova/nova \
         Nova/novakit/app/main.py Nova/novakit/setup/update.py Nova/novakit/ui/menubar.py \
         Nova/launcher/NovaLauncher.swift Nova/launcher/NovaCore.c Nova/audio/nova_audio.swift Nova/scripts/build_app.sh Nova/scripts/signing.sh; do
  [ -f "$MNT/$f" ] || fail "missing $f"
done
V="$(tr -d ' \n' < "$N/VERSION")"
case "$(basename "$DMG")" in
  "Nova-$V.dmg") ;;
  Nova-*.dmg) fail "the image name does not match its VERSION ($V)" ;;
esac
echo "   version $V"
for bad in .venv __pycache__ .scratch .pytest_cache .git; do
  [ -z "$(find "$N" -name "$bad" -print -quit)" ] || fail "$bad is inside the image"
done
[ ! -e "$N/bench/results" ] || fail "bench/results is inside the image"
[ ! -e "$N/audio/nova_audio" ] || fail "the built audio helper is inside the image"
[ -z "$(find "$N" -name '*.pyc' -print -quit)" ] || fail "compiled Python files are inside the image"
[ -z "$(find "$N" -type l -print -quit)" ] || fail "a symbolic link is inside the image"
[ -x "$N/install.sh" ] || fail "install.sh is not executable"
echo "   ok"

echo "== no keys or tokens"
PYTHONPATH="$ROOT" "$PY" - "$N" <<'CHECK' || fail "something that looks like a key or token is inside the image"
import sys
from pathlib import Path
from novakit.safety.secret_scan import secrets_in
bad = [p for p in Path(sys.argv[1]).rglob("*") if p.is_file() and secrets_in(p.read_text(errors="replace"))]
print(*bad, sep="\n", end="" if not bad else "\n")
sys.exit(bool(bad))
CHECK
echo "   none"

echo "== syntax"
bash -n "$N/install.sh" || fail "install.sh has a syntax error"
find "$N" -name '*.py' -exec "$PY" -I -c '
import ast, sys
for f in sys.argv[1:]:
    with open(f, "rb") as fh:
        ast.parse(fh.read(), f)
' {} + || fail "a Python file does not parse"
echo "   ok"

echo "== installer check from the image (changes nothing)"
NOVA_INSTALL_DIR="$SCRATCH/nova" /bin/bash "$N/install.sh" --check | sed 's/^/   /'
echo "PASS ($DMG)"
