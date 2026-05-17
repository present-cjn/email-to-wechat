#!/usr/bin/env bash
set -euo pipefail

UNIT_DIR="${SYSTEMD_USER_UNIT_DIR:-$HOME/.config/systemd/user}"
SERVICE_NAME="email-to-wechat-column.service"
TIMER_NAME="email-to-wechat-column.timer"

if command -v systemctl >/dev/null 2>&1; then
  systemctl --user disable --now "$TIMER_NAME" >/dev/null 2>&1 || true
  systemctl --user stop "$SERVICE_NAME" >/dev/null 2>&1 || true
fi

rm -f "$UNIT_DIR/$SERVICE_NAME" "$UNIT_DIR/$TIMER_NAME"

if command -v systemctl >/dev/null 2>&1; then
  systemctl --user daemon-reload >/dev/null 2>&1 || true
fi

echo "Uninstalled $TIMER_NAME"
