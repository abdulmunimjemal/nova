#!/bin/bash
# Build Nova.app, the native window, mascot and menu bar item, into macapp/build/. Nothing is installed.
#
#   macapp/build.sh            build
#   macapp/build.sh --test     run the unit tests first
#
# Needs the macOS 27 SDK; the Command Line Tools are enough. Signed ad hoc: the app asks macOS for no permissions,
# so there is nothing a new signature could lose.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$HERE")"
APP="$HERE/build/Nova.app"
cd "$HERE"

if [ "${1:-}" = "--test" ]; then
  # Named here because a first build with the Command Line Tools does not find the testing plugin by itself.
  PLUGINS="$(dirname "$(dirname "$(xcrun -f swift)")")/lib/swift/host/plugins/testing"
  swift test -Xswiftc -plugin-path -Xswiftc "$PLUGINS"
fi
swift build -c release --product NovaApp
BIN="$(swift build -c release --show-bin-path)/NovaApp"

NEW="$HERE/build/new.app"
rm -rf "$NEW"
mkdir -p "$NEW/Contents/MacOS" "$NEW/Contents/Resources"
cp "$BIN" "$NEW/Contents/MacOS/Nova"
strip -x "$NEW/Contents/MacOS/Nova" 2>/dev/null || true
ICON="$(find "$ROOT/assets/icon" -name '*.icns' -print -quit)"
if [ -n "$ICON" ]; then cp "$ICON" "$NEW/Contents/Resources/Nova.icns"; fi
cp "$ROOT/novakit/ui/avatar/parts.json" "$NEW/Contents/Resources/parts.json"    # the avatar's art (Panel/AvatarParts.swift)

cat > "$NEW/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Nova</string>
  <key>CFBundleDisplayName</key><string>Nova</string>
  <key>CFBundleIdentifier</key><string>local.nova.assistant.window</string>
  <key>CFBundleExecutable</key><string>Nova</string>
  <key>CFBundleIconFile</key><string>Nova</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$(tr -d '[:space:]' < "$ROOT/VERSION")</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>27.0</string>
  <key>LSUIElement</key><true/>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
</dict></plist>
PLIST
plutil -lint -s "$NEW/Contents/Info.plist"

codesign --force --sign - "$NEW"
rm -rf "$APP"
mv "$NEW" "$APP"
echo "Built $APP"
