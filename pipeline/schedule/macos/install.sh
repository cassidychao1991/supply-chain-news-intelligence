#!/bin/zsh
# Install the pipeline as a macOS launchd agent: `run.py due` every 30 minutes and at login.
# Usage: zsh pipeline/schedule/macos/install.sh [path to python]   (default: ~/.newsintel_venv/bin/python)
set -euo pipefail
PIPELINE_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
PROJECT_DIR="$(dirname "$PIPELINE_DIR")"
PYTHON="${1:-$HOME/.newsintel_venv/bin/python}"
LABEL="com.newsintel.pipeline"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG_DIR="$PROJECT_DIR/pipeline_data/logs"
mkdir -p "$LOG_DIR" "$HOME/Library/LaunchAgents"
[ -x "$PYTHON" ] || { echo "Python not found: $PYTHON"; exit 1; }
cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$PYTHON</string>
    <string>$PIPELINE_DIR/run.py</string>
    <string>due</string>
  </array>
  <key>WorkingDirectory</key><string>$PROJECT_DIR</string>
  <key>StartInterval</key><integer>1800</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$LOG_DIR/launchd.out.log</string>
  <key>StandardErrorPath</key><string>$LOG_DIR/launchd.err.log</string>
</dict>
</plist>
PLIST
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "Installed $PLIST"
echo "Runs every 30 minutes; the job itself decides whether the daily or weekly run is due."
echo "Check: launchctl print gui/$(id -u)/$LABEL | head -20 ; logs in $LOG_DIR"
