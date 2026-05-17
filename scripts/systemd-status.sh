#!/usr/bin/env bash
set -euo pipefail

SERVICE_NAME="email-to-wechat-column.service"
TIMER_NAME="email-to-wechat-column.timer"
JOURNAL_LINES="${JOURNAL_LINES:-100}"
LOG_DIR="${LOG_DIR:-logs}"

if ! command -v systemctl >/dev/null 2>&1; then
  echo "systemctl is not available on this server" >&2
  exit 1
fi

echo "== Timer =="
systemctl --user status "$TIMER_NAME" --no-pager || true

echo
echo "== Scheduled Runs =="
systemctl --user list-timers --all "$TIMER_NAME" --no-pager || true

echo
echo "== Recent Journal =="
journalctl --user -u "$SERVICE_NAME" -n "$JOURNAL_LINES" --no-pager || true

if [[ -f "$LOG_DIR/column-create-draft.log" ]]; then
  echo
  echo "== Recent App Log =="
  tail -n "$JOURNAL_LINES" "$LOG_DIR/column-create-draft.log" || true
fi
