#!/usr/bin/env bash
# disk-monitor uninstaller — removes LaunchAgent and CLI symlinks.
# Leaves ~/.disk-monitor/ in place so your history and overrides survive.
set -euo pipefail

LABEL="io.disk-monitor"
PLIST="$HOME/Library/LaunchAgents/${LABEL}.plist"
AUTOSAFE_PLIST="$HOME/Library/LaunchAgents/io.disk-monitor.autosafe.plist"
BIN_DIR="$HOME/bin"

for p in "$PLIST" "$AUTOSAFE_PLIST"; do
  if [[ -f "$p" ]]; then
    launchctl unload "$p" 2>/dev/null || true
    rm -f "$p"
    echo "✓ Removed $p"
  fi
done

for wrapper in disk-monitor-scan disk-review disk-autosafe; do
  if [[ -e "$BIN_DIR/$wrapper" ]]; then
    rm -f "$BIN_DIR/$wrapper"
    echo "✓ Removed $BIN_DIR/$wrapper"
  fi
done

echo
echo "Left intact: ~/.disk-monitor/  (your overrides, state, history)"
echo "  If you want a full wipe: rm -rf ~/.disk-monitor"
