#!/bin/bash
# Take Nova off this Mac.
#
#   nova uninstall            the app, the login item, the `nova` command, and its permissions in macOS
#   nova uninstall --data     also what Nova knows: memory, history, settings, models, logs, keys. Asks first.
#
# Never touched: this folder, and what was made for you in Documents/Nova Work.
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="local.nova.assistant"
DATA=0
case "${1:-}" in "") ;; --data) DATA=1 ;; *) sed -n '2,7p' "$0"; exit 2 ;; esac

if [ "$DATA" = 1 ]; then
  echo "This deletes what Nova remembers, its history, settings, models and logs, your voice ID, its access tokens and its keys in the Keychain."
  echo "It cannot be undone."
  printf 'Type delete to go on: '
  read -r answer
  [ "$answer" = delete ] || { echo "Nothing was changed."; exit 1; }
fi

"$HERE/nova" stop
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
if [ "$(readlink "$HOME/.local/bin/nova" 2>/dev/null)" = "$HERE/nova" ]; then rm -f "$HOME/.local/bin/nova"; fi
rm -rf "$HOME/Applications/Nova.app"
tccutil reset All "$LABEL" >/dev/null 2>&1 || true
echo "Nova is off this Mac."

if [ "$DATA" = 1 ]; then
  rm -rf "$HOME/Library/Application Support/Nova" "$HOME/Library/Logs/voice-assistant" "$HOME/.config/voice-assistant" "$HOME/.config/nova"
  while security delete-generic-password -s Nova >/dev/null 2>&1; do :; done
  echo "Its data is deleted."
else
  echo "Its data is still in ~/Library/Application Support/Nova. To delete that too: scripts/uninstall.sh --data"
fi
echo "You can delete the folder $HERE now. What was made for you is in Documents/Nova Work."
