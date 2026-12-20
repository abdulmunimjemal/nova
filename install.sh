#!/bin/bash
# Builds Nova.app into ~/Applications, makes it start at login, and installs
# the `nova` command (start | stop | restart | status | log).
#
#   ./install.sh            check this Mac, then install
#   ./install.sh --check    only report what would happen; changes nothing
#   ./install.sh --help
#
# Checks first (ported from Freefall's installer): macOS 14 or newer, Apple
# silicon, the Swift compiler, and a Python 3.12 venv with the pinned packages
# (made, or brought up to date, with uv: scripts/make_venv.sh). Run it again after
# a `git pull`: it builds only what changed. `nova update` does both.
#
# Nova runs from the folder this script is in (a git clone, for example), and
# Nova.app remembers that folder. Run from a read-only place (the Nova disk
# image), it first copies the Nova folder to NOVA_INSTALL_DIR (default ~/Nova).
# A Nova that came from a disk image before is moved aside, next to it, and not
# deleted; any other folder with files in it is refused. It clears the download
# quarantine flag on that copy only.
#
# The speech and voice models are downloaded later, during setup.
#
# Open at login: if you turned it off (launchctl disable), it stays off. If Nova
# is running, the login item is written but not loaded now, so no second Nova
# starts; it takes effect at the next login or `nova restart`. Never uses sudo.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
APP="$HOME/Applications/Nova.app"
LABEL="local.nova.assistant"
AGENT="$HOME/Library/LaunchAgents/$LABEL.plist"
INSTALL_DIR="${NOVA_INSTALL_DIR:-$HOME/Nova}"
CHECK=0
for arg in "$@"; do
  case "$arg" in
    --check) CHECK=1 ;;
    -h|--help) sed -n '2,28p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg (see --help)" >&2; exit 2 ;;
  esac
done

say() { printf '%s\n' "$*"; }
fail() { printf 'error: %s\n' "$*" >&2; exit 1; }
PROBLEMS=0
problem() {  # in --check mode, list every problem; otherwise stop at the first
  if [ "$CHECK" = 1 ]; then printf '  PROBLEM: %s\n' "$*"; PROBLEMS=$((PROBLEMS + 1)); else fail "$*"; fi
}
plan() { if [ "$CHECK" = 1 ]; then printf '  would: %s\n' "$*"; fi; }
ok() { if [ "$CHECK" = 1 ]; then printf '  ok: %s\n' "$*"; fi; }

# ------------------------------------------------------------------ preflight
if [ "$CHECK" = 1 ]; then say "Nova installer check (nothing will be changed)"; fi
[ "$(uname -s)" = Darwin ] || fail "Nova runs on macOS only."
ver=$(sw_vers -productVersion 2>/dev/null || echo 0)
major=${ver%%.*}
if [ "$major" -ge 14 ] 2>/dev/null; then
  ok "macOS $ver"
else
  problem "Nova needs macOS 14 or newer (this Mac has $ver)."
fi
arch=$(uname -m)
translated=$(sysctl -n sysctl.proc_translated 2>/dev/null || echo 0)
if [ "$arch" = arm64 ] && [ "$translated" != 1 ]; then
  ok "Apple silicon"
elif [ "$translated" = 1 ]; then
  problem "this shell runs under Rosetta; open a native Terminal and run the installer again."
else
  problem "Nova's speech models need Apple silicon; this Mac is $arch."
fi
if command -v swiftc >/dev/null 2>&1 && xcode-select -p >/dev/null 2>&1; then
  ok "Swift compiler ($(command -v swiftc))"
else
  problem "the Swift compiler is missing. Run: xcode-select --install"
fi
command -v codesign >/dev/null 2>&1 || problem "codesign is missing (it comes with the Command Line Tools: xcode-select --install)."

# --------------------------------------------------- copy off a read-only place
if [ ! -w "$HERE" ] || [ "${HERE#/Volumes/}" != "$HERE" ]; then
  say "  this copy of Nova is at $HERE (read-only or on a disk image)"
  ASIDE=""
  if [ -d "$INSTALL_DIR" ] && [ -n "$(ls -A "$INSTALL_DIR" 2>/dev/null)" ]; then
    if [ -e "$INSTALL_DIR/.git" ]; then
      problem "$INSTALL_DIR is a git clone of Nova. Update it with: nova update"
    elif [ ! -f "$INSTALL_DIR/nova.py" ] || [ ! -f "$INSTALL_DIR/VERSION" ]; then
      problem "$INSTALL_DIR already has files that are not Nova. Set NOVA_INSTALL_DIR to an empty folder."
    elif pgrep -f "$APP/Contents/MacOS/Nova" >/dev/null 2>&1; then
      problem "Nova is running. Stop it first (nova stop), then run the installer again."
    else
      ASIDE="$INSTALL_DIR-$(tr -d '[:space:]' < "$INSTALL_DIR/VERSION")-$(date +%Y%m%d-%H%M%S)"
      plan "move the Nova that is there to $ASIDE"
    fi
  fi
  if [ "$CHECK" = 1 ]; then
    plan "copy Nova to $INSTALL_DIR, clear the quarantine flag on that copy, and run its install.sh"
    say "  (the remaining checks run from the copy)"
    if [ "$PROBLEMS" = 0 ]; then say "Ready to install."; else say "$PROBLEMS problem(s) to fix first."; fi
    exit 0
  fi
  if [ -n "$ASIDE" ]; then
    mv "$INSTALL_DIR" "$ASIDE"
    say "Moved the Nova that was there to $ASIDE. Delete it once the new one works."
  fi
  mkdir -p "$INSTALL_DIR"
  ditto "$HERE" "$INSTALL_DIR" || fail "could not copy Nova to $INSTALL_DIR"
  if [ -n "$ASIDE" ] && [ -d "$ASIDE/.venv" ]; then mv "$ASIDE/.venv" "$INSTALL_DIR/.venv"; fi      # saves downloading the packages again
  xattr -dr com.apple.quarantine "$INSTALL_DIR" 2>/dev/null || true
  say "Copied Nova to $INSTALL_DIR"
  exec /bin/bash "$INSTALL_DIR/install.sh"
fi

# Nova.app finds this folder through its Info.plist (scripts/build_app.sh writes it there).

# ------------------------------------------------------------------- Python
PY="$HERE/.venv/bin/python"
if [ -x "$PY" ]; then
  if "$PY" -c 'import sys; sys.exit(0 if sys.version_info[:2] >= (3, 12) else 1)' 2>/dev/null; then
    ok "Python venv ($("$PY" -c 'import sys; print(sys.version.split()[0])'))"
  else
    problem "$HERE/.venv is older than Python 3.12. Move it aside and run the installer again."
  fi
fi
NEED_VENV=0
if ! /bin/bash "$HERE/scripts/make_venv.sh" --check 2>/dev/null; then
  NEED_VENV=1
  UV="$(command -v uv || true)"
  if [ -z "$UV" ] && [ -x "$HOME/.local/bin/uv" ]; then UV="$HOME/.local/bin/uv"; fi
  [ -n "$UV" ] || problem "uv is missing. Install it (https://docs.astral.sh/uv/), then run the installer again."
  [ -f "$HERE/requirements.txt" ] || problem "requirements.txt is missing from $HERE."
  plan "make or update .venv: Python 3.12 and the pinned packages"
fi

# The native app for the window, the mascot and the menu bar needs macOS 27 and its SDK; without them Nova has its older ones.
NATIVE=0
sdk=$(xcrun --sdk macosx --show-sdk-version 2>/dev/null || echo 0)
if [ "$major" -ge 27 ] 2>/dev/null && [ "${sdk%%.*}" -ge 27 ] 2>/dev/null; then NATIVE=1; fi

# ------------------------------------------------------------ login choice
LOGIN_OFF=0
if launchctl print-disabled "gui/$(id -u)" 2>/dev/null | grep -Eq "\"$LABEL\" => (disabled|true)"; then
  LOGIN_OFF=1
fi
NOVA_RUNNING=0
if pgrep -f "$APP/Contents/MacOS/Nova" >/dev/null 2>&1; then NOVA_RUNNING=1; fi

if [ "$CHECK" = 1 ]; then
  plan "build the audio helpers"
  plan "Nova.app: $(/bin/bash "$HERE/scripts/build_app.sh" --check "$APP")"
  if [ "$NATIVE" = 1 ]; then plan "build the Mac app for the window and the mascot"; fi
  plan "write $AGENT"
  if [ "$LOGIN_OFF" = 1 ]; then
    say "  open at login: off by your choice; it stays off"
  elif [ "$NOVA_RUNNING" = 1 ]; then
    say "  open at login: on; Nova is running, so the login item is not loaded now (no second Nova)"
  else
    plan "load the login item now, which starts Nova"
  fi
  plan "link $HOME/.local/bin/nova to $HERE/nova"
  if [ "$PROBLEMS" = 0 ]; then say "Ready to install."; else say "$PROBLEMS problem(s) to fix first."; fi
  exit 0
fi

if [ "$NEED_VENV" = 1 ]; then
  echo "Getting the Python packages..."
  UV="$UV" /bin/bash "$HERE/scripts/make_venv.sh"
fi

# ------------------------------------------------------------------ install
echo "Building the audio helper..."
swiftc -O -o "$HERE/audio/nova_audio" "$HERE/audio/nova_audio.swift"
echo "Building the call audio helper..."
swiftc -O -o "$HERE/audio/meeting_audio" "$HERE/audio/meeting_audio.swift" || echo "  (call audio helper not built: live call help stays off)"

# Rebuilt only when the launcher, its Info.plist or the signing identity changed: an unchanged app is never
# re-signed, so macOS keeps its permissions. Signed with "Nova Local Signing" when that identity exists
# (scripts/signing.sh), else ad hoc with a warning.
/bin/bash "$HERE/scripts/signing.sh" ensure || echo "  (no signing identity: macOS may ask for Nova's permissions again after an update)"
/bin/bash "$HERE/scripts/build_app.sh" "$APP"

if [ "$NATIVE" = 1 ]; then
  echo "Building the Mac app for the window and the mascot..."
  mkdir -p "$HERE/macapp/.build"
  if /bin/bash "$HERE/macapp/build.sh" > "$HERE/macapp/.build/install.log" 2>&1; then (cd "$HERE" && "$PY" -m novakit.ui.native auto) >/dev/null
  else echo "  (not built: Nova uses its older window. Why: $HERE/macapp/.build/install.log)"; fi
fi

mkdir -p "$(dirname "$AGENT")"
cat > "$AGENT" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>local.nova.assistant</string>
  <key>ProgramArguments</key>
  <array><string>/usr/bin/open</string><string>-g</string><string>-a</string><string>$APP</string></array>
  <key>RunAtLoad</key><true/>
</dict>
</plist>
PLIST
if [ "$LOGIN_OFF" = 1 ]; then
  echo "Open at login is off (your choice), so it stays off."
  echo "  To turn it on: launchctl enable gui/$(id -u)/$LABEL"
elif [ "$NOVA_RUNNING" = 1 ]; then
  echo "Nova is running, so the login item was not loaded now (that would start a second Nova)."
  echo "  It takes effect at the next login. To use the new build now: nova restart"
else
  echo "Starting Nova at login..."
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$AGENT"
fi

mkdir -p "$HOME/.local/bin"
ln -sf "$HERE/nova" "$HOME/.local/bin/nova"
if [ "$LOGIN_OFF" = 1 ]; then
  echo "Done. Use: nova start | stop | restart | status | log"
else
  echo "Done. Nova starts at login. Use: nova start | stop | restart | status | log"
fi
