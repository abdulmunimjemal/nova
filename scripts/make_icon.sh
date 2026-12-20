#!/bin/bash
# Build assets/icon/AppIcon.icns from assets/icon/nova-icon.html (headless Chrome, sips, iconutil).
# Run after changing the icon's HTML; build_app.sh only copies the .icns into Nova.app.
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$HERE/assets/icon/nova-icon.html"
OUT="$HERE/assets/icon/AppIcon.icns"
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
[ -x "$CHROME" ] || CHROME="/Applications/Chromium.app/Contents/MacOS/Chromium"
[ -x "$CHROME" ] || { echo "make_icon: needs Google Chrome or Chromium" >&2; exit 1; }
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
"$CHROME" --headless=new --disable-gpu --hide-scrollbars --force-device-scale-factor=1 \
  --user-data-dir="$WORK/profile" --default-background-color=00000000 --window-size=1024,1024 \
  --screenshot="$WORK/icon_1024.png" "file://$SRC" >/dev/null 2>&1
SET="$WORK/AppIcon.iconset"; mkdir -p "$SET"
for s in 16 32 128 256 512; do
  sips -z $s $s "$WORK/icon_1024.png" --out "$SET/icon_${s}x${s}.png" >/dev/null
  d=$((s * 2)); sips -z $d $d "$WORK/icon_1024.png" --out "$SET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$SET" -o "$OUT"
cp "$WORK/icon_1024.png" "$HERE/assets/icon/icon_1024.png"
echo "Built $OUT"
