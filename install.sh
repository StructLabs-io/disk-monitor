#!/usr/bin/env bash
# disk-monitor installer — macOS only.
# Creates a self-contained venv at ~/.disk-monitor/venv so we don't touch
# the system Python (PEP 668 / externally-managed-environment).
set -euo pipefail

if [[ "$(uname)" != "Darwin" ]]; then
  echo "disk-monitor is macOS-only." >&2
  exit 1
fi

DIR="$(cd "$(dirname "$0")" && pwd)"
LABEL="io.disk-monitor"
PLIST="$HOME/Library/LaunchAgents/${LABEL}.plist"
AUTOSAFE_LABEL="io.disk-monitor.autosafe"
AUTOSAFE_PLIST="$HOME/Library/LaunchAgents/${AUTOSAFE_LABEL}.plist"
STATE_DIR="$HOME/.disk-monitor"
VENV="$STATE_DIR/venv"
BIN_DIR="$HOME/bin"

# Pick a random minute 0–59 for hourly runs
MINUTE=$(( RANDOM % 60 ))
# Pick a random hour/minute for the daily auto-safe sweep
AUTOSAFE_HOUR=$(( RANDOM % 24 ))
AUTOSAFE_MINUTE=$(( RANDOM % 60 ))

mkdir -p "$STATE_DIR/log" "$BIN_DIR" "$(dirname "$PLIST")"
chmod +x "$DIR/scan.py" "$DIR/review.py"

SYS_PYTHON="$(command -v python3 || true)"
if [[ -z "$SYS_PYTHON" ]]; then
  echo "error: python3 not found in PATH" >&2
  exit 1
fi

# Create or refresh the venv
if [[ ! -x "$VENV/bin/python3" ]]; then
  echo "Creating venv at $VENV ..."
  "$SYS_PYTHON" -m venv "$VENV"
fi

"$VENV/bin/python3" -m pip install --upgrade --quiet pip
"$VENV/bin/python3" -m pip install --quiet pyyaml

PYTHON_BIN="$VENV/bin/python3"

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>${PYTHON_BIN}</string>
    <string>${DIR}/scan.py</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Minute</key>
    <integer>${MINUTE}</integer>
  </dict>
  <key>RunAtLoad</key>
  <true/>
  <key>StandardOutPath</key>
  <string>${STATE_DIR}/log/scan.out</string>
  <key>StandardErrorPath</key>
  <string>${STATE_DIR}/log/scan.err</string>
</dict>
</plist>
EOF

# (Re)load the LaunchAgent
launchctl unload "$PLIST" 2>/dev/null || true
launchctl load "$PLIST"

# Daily auto-safe sweep LaunchAgent — deletes only findings flagged
# `auto_safe` and not `locked` (regenerating caches). Never touches the
# Claude VM bundle, browser profiles, code-sign clones, backups, etc.
cat > "$AUTOSAFE_PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${AUTOSAFE_LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>${PYTHON_BIN}</string>
    <string>${DIR}/review.py</string>
    <string>--auto-safe</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key>
    <integer>${AUTOSAFE_HOUR}</integer>
    <key>Minute</key>
    <integer>${AUTOSAFE_MINUTE}</integer>
  </dict>
  <key>StandardOutPath</key>
  <string>${STATE_DIR}/log/autosafe.out</string>
  <key>StandardErrorPath</key>
  <string>${STATE_DIR}/log/autosafe.err</string>
</dict>
</plist>
EOF

launchctl unload "$AUTOSAFE_PLIST" 2>/dev/null || true
launchctl load "$AUTOSAFE_PLIST"

# Wrapper scripts in ~/bin that invoke the venv python explicitly.
# (We can't symlink the .py files because they'd run with system python.)
cat > "$BIN_DIR/disk-monitor-scan" <<EOF
#!/usr/bin/env bash
exec "${PYTHON_BIN}" "${DIR}/scan.py" "\$@"
EOF
cat > "$BIN_DIR/disk-review" <<EOF
#!/usr/bin/env bash
exec "${PYTHON_BIN}" "${DIR}/review.py" "\$@"
EOF
# disk-autosafe: run the non-interactive auto-safe sweep on demand.
# Add --dry-run to preview what would be deleted.
cat > "$BIN_DIR/disk-autosafe" <<EOF
#!/usr/bin/env bash
exec "${PYTHON_BIN}" "${DIR}/review.py" --auto-safe "\$@"
EOF
chmod +x "$BIN_DIR/disk-monitor-scan" "$BIN_DIR/disk-review" "$BIN_DIR/disk-autosafe"

echo "✓ Installed."
echo "  venv:        $VENV"
echo "  LaunchAgent: $PLIST  (hourly at minute :$(printf '%02d' "$MINUTE"))"
echo "  Auto-safe:   $AUTOSAFE_PLIST  (daily at $(printf '%02d:%02d' "$AUTOSAFE_HOUR" "$AUTOSAFE_MINUTE"))"
echo "  CLIs:        $BIN_DIR/disk-monitor-scan, $BIN_DIR/disk-review, $BIN_DIR/disk-autosafe"
echo "  State:       $STATE_DIR"
echo
echo "If \"\$HOME/bin\" isn't in your PATH, add this to ~/.zshrc:"
echo "    export PATH=\"\$HOME/bin:\$PATH\""
echo
echo "Personalize: copy targets.local.yaml.example and config.local.yaml.example"
echo "             to $STATE_DIR/ and edit. See CONFIG.md."
