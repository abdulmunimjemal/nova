#!/bin/sh
# Build Nova-<version>.dmg: the Nova source tree (no .venv, caches, bench
# results or built helpers), its installer and a short read-me, for another
# Apple silicon Mac (ported from Freefall's scripts/build_dmg.sh).
#
#   scripts/build_dmg.sh [OUT_DIR] [--check]     OUT_DIR defaults to /tmp
#
# Nothing is mounted or opened while building: the image is made with
# `hdiutil create -srcfolder`. With --check, scripts/check_dmg.sh then attaches
# it read-only and hidden from Finder, checks it and detaches it.
#
# The release files come from `python -m novakit.setup.update stage`, the same list a signed
# update carries, and that step refuses any file that looks like a key or token.
# Optional: NOVA_SIGN_ID="Developer ID Application: Name (TEAMID)" (in the login
# keychain) signs the DMG. It is not notarized: the image holds source files and
# an installer run from Terminal, not an app, and install.sh clears the
# quarantine flag only on its own copy.
# Output: OUT_DIR/Nova-<version>.dmg and OUT_DIR/Nova-<version>.dmg.sha256
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT=/tmp
CHECK=0
for arg in "$@"; do
  case "$arg" in
    --check) CHECK=1 ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    -*) echo "unknown option: $arg (see --help)" >&2; exit 2 ;;
    *) OUT="$arg" ;;
  esac
done

step() { printf '\n==> %s\n' "$1"; }
fail() { printf '\nerror: %s\n' "$1" >&2; exit 1; }
START=$(date +%s)

[ "$(uname -s)" = Darwin ] || fail "the DMG is built on macOS"
command -v hdiutil >/dev/null 2>&1 || fail "hdiutil not found"
PY="$ROOT/.venv/bin/python"
[ -x "$PY" ] || fail "no $PY: run install.sh first"
VERSION="$(tr -d ' \n' < "$ROOT/VERSION" 2>/dev/null || true)"
echo "$VERSION" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$' || fail "VERSION must hold a version like 1.2.3"
mkdir -p "$OUT"
OUT="$(cd "$OUT" && pwd)"
DMG="$OUT/Nova-$VERSION.dmg"

WORK="$(mktemp -d "${TMPDIR:-/tmp}/nova-dmg.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT INT TERM
DMGROOT="$WORK/root"
mkdir -p "$DMGROOT"

step "Nova $VERSION source tree"
( cd "$ROOT" && "$PY" -m novakit.setup.update stage "$DMGROOT/Nova" )
chmod +x "$DMGROOT/Nova/install.sh" "$DMGROOT/Nova/nova" 2>/dev/null || true

step "Read-me"
cat > "$DMGROOT/READ ME.txt" <<README
Nova $VERSION

Nova is a voice assistant for macOS. It runs from its own folder with a
Python environment, and a small Nova.app starts it at login.

Needs: macOS 14 or newer, Apple silicon, the Command Line Tools
(xcode-select --install) and uv (https://docs.astral.sh/uv/).

Install:
1. Open Terminal.
2. Check first. This only reports what would happen:
   /bin/bash "/Volumes/Nova $VERSION/Nova/install.sh" --check
3. Install:
   /bin/bash "/Volumes/Nova $VERSION/Nova/install.sh"
   It copies Nova to ~/Nova (set
   NOVA_INSTALL_DIR to use another empty folder), creates the Python
   environment, builds Nova.app in ~/Applications and starts it at login.

Already have Nova from a disk image? Stop it (nova stop) and do the same. The
old folder is moved aside, and your data stays. A Nova from git clone is
updated with: nova update install

Help: https://abdulmunimjemal.github.io/nova/
Free for noncommercial use: see Nova/LICENSE.

No API keys or personal data are in this image. Add your own keys after
installing.
README

step "Leak check"
# Secrets are refused by the stage step. The home folder in a file is only a
# warning: some notes name paths on the build Mac.
LEAKS="$(grep -rlF -e "$HOME" "$DMGROOT" 2>/dev/null | sed "s|$DMGROOT/||" | head -10 || true)"
if [ -n "$LEAKS" ]; then
  echo "   note: these files mention $HOME:"
  echo "$LEAKS" | sed 's/^/     /'
else
  echo "   none"
fi

step "Nova-$VERSION.dmg"
rm -f "$DMG"
hdiutil create -quiet -volname "Nova $VERSION" -srcfolder "$DMGROOT" -fs APFS -format ULMO -ov "$DMG"
if [ -n "${NOVA_SIGN_ID:-}" ]; then
  codesign --force --timestamp --sign "$NOVA_SIGN_ID" "$DMG"
  SIGNED="signed"
else
  SIGNED="not signed (set NOVA_SIGN_ID to sign it)"
fi
hdiutil verify -quiet "$DMG"
( cd "$OUT" && shasum -a 256 "Nova-$VERSION.dmg" > "Nova-$VERSION.dmg.sha256" )

END=$(date +%s)
SIZE=$(du -h "$DMG" | cut -f1 | tr -d ' ')
step "Built $DMG ($SIZE) in $((END - START)) s, $SIGNED, not notarized"
cat "$OUT/Nova-$VERSION.dmg.sha256"
echo "    Check it: scripts/check_dmg.sh \"$DMG\""
if [ "$CHECK" = 1 ]; then
  "$ROOT/scripts/check_dmg.sh" "$DMG"
fi
