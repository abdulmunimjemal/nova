#!/bin/bash
# Build Nova.app (the launcher, launcher/NovaLauncher.swift, and Contents/Helpers/NovaCore.app, the process that
# runs Nova's Python code under Nova's name, launcher/NovaCore.c) only when its inputs changed.
#
#   scripts/build_app.sh [APP]            default ~/Applications/Nova.app
#
# The app starts Nova from the folder this script is in: its path is written into the Info.plist (NovaDir).
#   scripts/build_app.sh --check [APP]    say whether it would rebuild; changes nothing
#   scripts/build_app.sh --force [APP]    rebuild and sign even when nothing changed
#
# Inputs: the launcher and NovaCore sources, the Info.plist this script writes (it holds VERSION), the app icon and the signing
# identity (scripts/signing.sh identity, or ad hoc). Their SHA-256 is kept in the app at
# Contents/Resources/build-inputs.sha256. When it matches and the signature is intact, the app is left
# exactly as it is: not rebuilt, not re-signed. That matters for permissions: macOS ties Accessibility,
# Screen Recording and the microphone to the signature, and an ad hoc signature changes on every build.
#
# Signing: with the "Nova Local Signing" identity when it exists (scripts/signing.sh), so the designated
# requirement names the certificate and survives rebuilds. Otherwise ad hoc, with a warning.
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
CHECK=0
FORCE=0
APP=""
for arg in "$@"; do
  case "$arg" in
    --check) CHECK=1 ;;
    --force) FORCE=1 ;;
    -h|--help) sed -n '2,18p' "$0"; exit 0 ;;
    -*) echo "unknown option: $arg (see --help)" >&2; exit 2 ;;
    *) APP="$arg" ;;
  esac
done
APP="${APP:-$HOME/Applications/Nova.app}"
APP="${APP%/}"
SRC="$HERE/launcher/NovaLauncher.swift"
CORE_SRC="$HERE/launcher/NovaCore.c"
CORE_ENTITLEMENTS="$HERE/launcher/NovaCore.entitlements"
CORE_REL="Contents/Helpers/NovaCore.app"
SIGNING="$HERE/scripts/signing.sh"
STAMP_REL="Contents/Resources/build-inputs.sha256"
ICON="$HERE/assets/icon/AppIcon.icns"     # made by scripts/make_icon.sh

xml_escape() { printf '%s' "$1" | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g'; }

info_plist() {
  local version
  version="$(tr -d ' \n' < "$HERE/VERSION" 2>/dev/null || true)"
  cat <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key><string>local.nova.assistant</string>
  <key>CFBundleName</key><string>Nova</string>
  <key>CFBundleDisplayName</key><string>Nova</string>
  <key>CFBundleExecutable</key><string>Nova</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>${version:-1.0}</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSUIElement</key><true/>
  <key>NSMicrophoneUsageDescription</key><string>Nova listens for "Hey Nova" and your questions. Your voice is turned into text on this Mac.</string>
  <key>NSLocationUsageDescription</key><string>Nova uses this Mac's location to answer "near me" questions, and keep your time zone and what you schedule right. Your exact position stays on this Mac; only your city is shared with web search.</string>
  <key>NSLocationWhenInUseUsageDescription</key><string>Nova uses this Mac's location to answer "near me" questions, and keep your time zone and what you schedule right. Your exact position stays on this Mac; only your city is shared with web search.</string>
  <key>NovaLocate</key><integer>1</integer>
  <key>NovaNotify</key><integer>1</integer>
  <key>NovaDir</key><string>$(xml_escape "$HERE")</string>
</dict>
</plist>
PLIST
}

core_plist() {
  local version
  version="$(tr -d ' \n' < "$HERE/VERSION" 2>/dev/null || true)"
  cat <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key><string>local.nova.assistant.core</string>
  <key>CFBundleName</key><string>Nova</string>
  <key>CFBundleDisplayName</key><string>Nova</string>
  <key>CFBundleExecutable</key><string>Nova</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>${version:-1.0}</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSUIElement</key><true/>
  <key>NSMicrophoneUsageDescription</key><string>Nova listens for "Hey Nova" and your questions. Your voice is turned into text on this Mac.</string>
  <key>NSAppleEventsUsageDescription</key><string>Nova controls apps such as Chrome and Finder when you ask it to.</string>
</dict>
</plist>
PLIST
}

inputs_hash() {                        # $1: the signing identity, or adhoc
  { printf 'launcher\n'; cat "$SRC"; printf '\ncore\n'; cat "$CORE_SRC" "$CORE_ENTITLEMENTS"; core_plist
    printf '\ninfo.plist\n'; info_plist; printf '\nicon\n'; shasum -a 256 "$ICON"; printf '\nsign %s\n' "$1"; } \
    | shasum -a 256 | awk '{print $1}'
}

IDENTITY="$(/bin/bash "$SIGNING" identity 2>/dev/null || true)"
SIGN_AS="${IDENTITY:-adhoc}"
HASH="$(inputs_hash "$SIGN_AS")"

up_to_date() {
  [ -x "$APP/Contents/MacOS/Nova" ] && [ -f "$APP/$STAMP_REL" ] || return 1
  [ "$(cat "$APP/$STAMP_REL")" = "$HASH" ] || return 1
  codesign --verify --strict "$APP" 2>/dev/null
}

if [ "$FORCE" = 0 ] && up_to_date; then
  echo "Nova.app is up to date (launcher, Info.plist and signing unchanged): not rebuilt, not re-signed."
  exit 0
fi
if [ "$CHECK" = 1 ]; then
  if [ -n "$IDENTITY" ]; then how="with $(/bin/bash "$SIGNING" kind 2>/dev/null || echo local) identity $IDENTITY"; else how="ad hoc (no \"Nova Local Signing\" identity)"; fi
  echo "would rebuild $APP and sign it $how"
  exit 0
fi

echo "Building Nova.app..."
mkdir -p "$(dirname "$APP")"
STAGE="$(dirname "$APP")/.$(basename "$APP").building.$$"
rm -rf "$STAGE"
trap 'rm -rf "$STAGE"' EXIT
mkdir -p "$STAGE/Contents/MacOS" "$STAGE/Contents/Resources"
swiftc -O -suppress-warnings -o "$STAGE/Contents/MacOS/Nova" "$SRC"
info_plist > "$STAGE/Contents/Info.plist"
cp "$ICON" "$STAGE/Contents/Resources/AppIcon.icns"
printf '%s\n' "$HASH" > "$STAGE/$STAMP_REL"

# NovaCore.app, signed before the app around it. The executable is called Nova: Activity Monitor shows that name.
CORE="$STAGE/$CORE_REL"
mkdir -p "$CORE/Contents/MacOS" "$CORE/Contents/Resources"
clang -O2 -o "$CORE/Contents/MacOS/Nova" "$CORE_SRC"
core_plist > "$CORE/Contents/Info.plist"
cp "$ICON" "$CORE/Contents/Resources/AppIcon.icns"
if [ -z "$IDENTITY" ] || ! /bin/bash "$SIGNING" sign "$CORE" "$CORE_ENTITLEMENTS"; then
  codesign --force --timestamp=none -s - "$CORE"
fi

if [ -n "$IDENTITY" ] && /bin/bash "$SIGNING" sign "$STAGE"; then
  if [ "$(/bin/bash "$SIGNING" kind 2>/dev/null)" = developer-id ]; then
    echo "Signed with your Apple Developer ID ($IDENTITY): macOS keeps Nova's permissions across rebuilds."
  else
    echo "Signed with \"Nova Local Signing\" ($IDENTITY): macOS keeps Nova's permissions across rebuilds."
  fi
else
  if [ -n "$IDENTITY" ]; then
    # The stamp says which identity signed it; ad hoc is a different input, so record that instead.
    SIGN_AS=adhoc
    HASH="$(inputs_hash "$SIGN_AS")"
    printf '%s\n' "$HASH" > "$STAGE/$STAMP_REL"
  fi
  codesign --force --timestamp=none -s - "$STAGE"
  cat >&2 <<WARN
warning: Nova.app is signed ad hoc (no usable "Nova Local Signing" identity). macOS ties Nova's
         permissions (Accessibility, Screen Recording, Microphone) to this exact build, so this
         rebuild turns them off until you switch Nova on again in System Settings > Privacy & Security.
         Builds that change nothing are skipped, so they keep the permissions. For a stable signature,
         create the identity once: $SIGNING ensure
WARN
fi

rm -rf "$APP"
mv "$STAGE" "$APP"
trap - EXIT
echo "Built $APP"
codesign -dr - "$APP" 2>/dev/null | sed -n 's/^\(# \)\{0,1\}designated => /  designated requirement: /p'
