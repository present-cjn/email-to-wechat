#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UNIT_DIR="${SYSTEMD_USER_UNIT_DIR:-$HOME/.config/systemd/user}"
SERVICE_NAME="email-to-wechat-column.service"
TIMER_NAME="email-to-wechat-column.timer"

if ! command -v systemctl >/dev/null 2>&1; then
  echo "systemctl is not available on this server" >&2
  exit 1
fi

mkdir -p "$UNIT_DIR"

ESCAPED_ROOT="${ROOT_DIR//\\/\\\\}"
ESCAPED_ROOT="${ESCAPED_ROOT//&/\\&}"

sed "s|__PROJECT_DIR__|$ESCAPED_ROOT|g" \
  "$ROOT_DIR/deploy/systemd/$SERVICE_NAME" \
  > "$UNIT_DIR/$SERVICE_NAME"
cp "$ROOT_DIR/deploy/systemd/$TIMER_NAME" "$UNIT_DIR/$TIMER_NAME"

systemctl --user daemon-reload
systemctl --user enable --now "$TIMER_NAME"

echo "Installed $TIMER_NAME"
systemctl --user list-timers --all "$TIMER_NAME" --no-pager || true

if command -v loginctl >/dev/null 2>&1; then
  linger_state="$(loginctl show-user "$USER" -p Linger --value 2>/dev/null || true)"
  if [[ "$linger_state" != "yes" ]]; then
    echo
    echo "Note: systemd user timers may stop after logout unless lingering is enabled."
    echo "On a cloud server, consider running:"
    echo "  sudo loginctl enable-linger $USER"
  fi
fi
