#!/usr/bin/env bash
# disk-monitor uninstaller — removes LaunchAgent and CLI symlinks.
# Leaves ~/.disk-monitor/ in place so your history and overrides survive.
set -euo pipefail

LABEL="io.disk-monitor"
PLIST="$HOME/Library/LaunchAgents/${LABEL}.plist"
BIN_DIR="$HOME/bin"

if [[ -f "$PLIST" ]]; then
  launchctl unload "$PLIST" 2>/dev/null || true
  rm -f "$PLIST"
  echo "✓ Removed $PLIST"
fi

for wrapper in disk-monitor-scan disk-review; do
  if [[ -e "$BIN_DIR/$wrapper" ]]; then
    rm -f "$BIN_DIR/$wrapper"
    echo "✓ Removed $BIN_DIR/$wrapper"
  fi
done

echo
echo "Left intact: ~/.disk-monitor/  (your overrides, state, history)"
echo "  If you want a full wipe: rm -rf ~/.disk-monitor"
