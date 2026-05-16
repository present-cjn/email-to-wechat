#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${ENV_FILE:-.env}"
COLUMN_SCHEDULE="${COLUMN_SCHEDULE:-mwf}"
LOG_DIR="${LOG_DIR:-logs}"

cd "$ROOT_DIR"
mkdir -p "$LOG_DIR"

PYTHONPATH=src python3 -m email_to_wechat --env-file "$ENV_FILE" run-column \
  --schedule "$COLUMN_SCHEDULE" \
  --dry-run \
  --save-run \
  >> "$LOG_DIR/column-dry-run.log" 2>&1
