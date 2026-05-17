#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${ENV_FILE:-.env}"
PYTHON_BIN="${PYTHON_BIN:-}"

cd "$ROOT_DIR"

if [[ -z "$PYTHON_BIN" ]]; then
  if [[ -x ".venv/bin/python" ]]; then
    PYTHON_BIN=".venv/bin/python"
  else
    PYTHON_BIN="python3"
  fi
fi

PYTHONPATH=src "$PYTHON_BIN" -m email_to_wechat --env-file "$ENV_FILE" check-config
PYTHONPATH=src "$PYTHON_BIN" -m email_to_wechat --env-file "$ENV_FILE" check-wechat
